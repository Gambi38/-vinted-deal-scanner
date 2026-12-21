"""Pure decision engine for well-evidenced, out-of-catalogue repair cases."""
from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from statistics import median


def _text(value):
    return " ".join(value.strip().split()) if isinstance(value, str) else ""


def _identity(value):
    # Keep punctuation: SKU A-123 is not assumed to be A123.
    return unicodedata.normalize("NFKC", _text(value)).casefold()


def _decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and 0 <= result <= 100000000 else None


def _euros(value):
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_DOWN)) if value is not None else None


def _different_evidence(rows):
    for row in rows:
        if isinstance(row, Mapping):
            yield row


def evaluate_economics(*, exact_model, asking_price, parts=(), part_free_quote=None,
                       inbound_shipping=None, buyer_protection=None, resale_fees=None,
                       labor=None, reserves=None, verified_sales=(), min_margin=100,
                       max_purchase=300, blocking_risks=()):
    """Estimate with explicitly supplied evidence only. All amounts are EUR.

    Five distinct confirmed sold comparables of the exact full variant are
    required; callers attest verification with literal True and supply an
    evidence reference for each record. Use canonical model/variant names,
    not family names. delivered_cost includes any part shipping and taxes.
    The price ceiling treats supplied costs as fixed at the modeled amounts.
    """
    identity = _identity(exact_model)
    price, target, cap = map(_decimal, (asking_price, min_margin, max_purchase))
    missing = []
    if blocking_risks:
        risks = (blocking_risks,) if isinstance(blocking_risks, str) else blocking_risks
        missing.extend("Risque bloquant : " + (_text(risk) or "diagnostic non résolu") for risk in risks)
    if not identity:
        missing.append("Référence exacte et variante de l'appareil")
    if price is None or price <= 0:
        missing.append("Prix d'achat demandé valide")
    if target is None or cap is None or cap <= 0:
        missing.append("Plafond d'achat et objectif de marge valides")
    elif target < 100 or cap > 300:
        # Keep the user's hard limits even if a caller sends looser defaults.
        target, cap = max(target, Decimal(100)), min(cap, Decimal(300))

    part_rows = tuple(parts or ())
    part_total = None
    quote_cost = None
    if part_rows and part_free_quote is not None:
        missing.append("Choisir un scénario : pièces livrées ou devis sans pièce")
    elif part_rows:
        delivered = []
        for i, row in enumerate(part_rows, 1):
            if (identity and isinstance(row, Mapping)
                and _identity(row.get("exact_model")) == identity
                and _identity(row.get("currency", "EUR")) == "eur"
                and row.get("exact_compatibility") is True
                and row.get("deliverable") is True
                and _text(row.get("evidence"))
                and (amount := _decimal(row.get("delivered_cost"))) is not None):
                delivered.append(amount)
            else:
                missing.append(f"Pièce {i} : compatibilité exacte, disponibilité livrable, prix livré et preuve")
        if len(delivered) == len(part_rows):
            part_total = sum(delivered, Decimal(0))
    elif isinstance(part_free_quote, Mapping):
        row = part_free_quote
        if (identity and _identity(row.get("exact_model")) == identity
            and _identity(row.get("currency", "EUR")) == "eur"
            and row.get("parts_not_needed") is True and row.get("labor_included") is True
            and _text(row.get("evidence"))
            and (amount := _decimal(row.get("delivered_cost"))) is not None):
            part_total, quote_cost = Decimal(0), amount
        else:
            missing.append("Devis complet sans pièce, main-d'œuvre comprise, pour le modèle exact")
    else:
        missing.append("Prix livré des pièces compatibles ou devis complet sans pièce")

    costs = {
        "inbound_shipping": _decimal(inbound_shipping),
        "buyer_protection": _decimal(buyer_protection),
        "resale_fees": _decimal(resale_fees),
        "labor": _decimal(labor),
        "reserves": _decimal(reserves),
    }
    names = {
        "inbound_shipping":"livraison de l'appareil à l'achat",
        "buyer_protection":"protection acheteur",
        "resale_fees":"frais de revente et d'expédition à charge vendeur",
        "labor":"main-d'œuvre",
        "reserves":"imprévus",
    }
    if quote_cost is not None:
        if costs["labor"] not in (None, Decimal(0)):
            missing.append("Main-d'œuvre déjà incluse dans le devis : ne pas la compter en double")
        costs["labor"] = quote_cost
    for name, amount in costs.items():
        if amount is None:
            missing.append(f"Coût à renseigner : {names[name]}")

    comparables = {}
    conflicts = set()
    references = {}
    for row in _different_evidence(verified_sales or ()):
        reference = _identity(row.get("evidence"))
        sale_price = _decimal(row.get("price"))
        if (not identity or _identity(row.get("exact_model")) != identity
            or _identity(row.get("currency", "EUR")) != "eur"
            or row.get("verified") is not True or _identity(row.get("status")) != "sold"
            or not reference or sale_price is None or sale_price <= 0):
            continue
        delay = _decimal(row.get("days_to_sell"))
        key = references.get(reference) or _identity(row.get("sale_id")) or reference
        references[reference] = key
        if key in comparables and comparables[key][0] != sale_price:
            conflicts.add(key)
        elif key not in comparables or comparables[key][1] is None:
            comparables[key] = (sale_price, delay)
    sales = [row for key, row in comparables.items() if key not in conflicts]
    ordered = sorted(row[0] for row in sales)
    delays = [row[1] for row in sales if row[1] is not None]
    if len(ordered) < 5:
        missing.append(f"Ventes vérifiées du modèle exact : {len(ordered)}/5")
        resale = None
    else:
        # Lower quartile by nearest rank; does not price to optimistic listings.
        resale = ordered[math.ceil(len(ordered) / 4) - 1]

    margin = ceiling = all_in = None
    if missing:
        status = "A_VERIFIER"
        reason = " ; ".join(missing)
    else:
        extra = sum(costs.values(), Decimal(0)) + part_total
        all_in = price + extra
        margin = resale - all_in
        ceiling = min(cap, max(Decimal(0), resale - extra - target))
        if price <= ceiling and ceiling > 0:
            status = "AFFAIRE"
            reason = "Budget et marge cible atteints selon les preuves et les coûts saisis."
        elif ceiling > 0:
            status = "A_NEGOCIER"
            reason = "Le prix affiché dépasse le plafond calculé : ne pas acheter à ce prix."
        else:
            status = "HORS_BUDGET"
            reason = "Aucun prix d'achat positif ne permet d'atteindre la marge cible."

    return {
        "status": status, "reason": reason, "missing": missing,
        "exact_model": _text(exact_model) or None,
        "asking_price": _euros(price), "parts": _euros(part_total),
        "costs": {name: _euros(amount) for name, amount in costs.items()},
        "all_in": _euros(all_in), "margin": _euros(margin), "max_offer": _euros(ceiling),
        "max_purchase": _euros(cap), "min_margin": _euros(target),
        "resale": _euros(resale), "resale_basis": "lowest_quartile_confirmed_exact_sales" if resale is not None else None,
        "sales_count": len(ordered), "sales_with_known_delay": len(delays),
        "median_days_to_sell": float(median(delays)) if len(delays) >= 5 else None,
    }

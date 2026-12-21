"""Mode « À réparer » : acheter une console en panne, la réparer, la revendre.

Règles (modifiables dans reparations.json, section ``regles``) :

* modèle EXACT reconnu (variantes et exclusions par modèle) ;
* panne IDENTIFIABLE dans le titre (mots-clés FR/NL par panne) ;
* pièce DISPONIBLE avec un prix connu ;
* prix de revente PRUDENT connu ;
* achat ≤ ``achat_max`` (300 €) ET marge ≥ ``marge_min`` (100 €) après
  pièces, protection acheteur, livraison et autres frais.

Si une information manque, l'annonce est classée « À vérifier » avec la liste
de ce qui manque, jamais « Affaire ». Si tout est connu mais que le vendeur
demande trop, elle est classée « À négocier » avec le prix plafond à proposer.

Prix plafond = ce qu'il ne faut pas dépasser pour garder la marge minimale :

    prix + protection(prix) + livraison + pièces + autres frais + marge ≤ revente
    protection(prix) = fixe + pct × prix
    => plafond = (revente − pièces − autres − marge − livraison − fixe) / (1 + pct)

Exemple : revente 350, pièce 70, ~15 € de frais, marge 100 -> ≈ 165 € max.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CATALOG_PATH = ROOT / "reparations.json"

AFFAIRE, A_VERIFIER, A_NEGOCIER = "AFFAIRE", "A_VERIFIER", "A_NEGOCIER"
FAMILIES = ("console", "pc", "mac", "audio", "photo", "other")
SPECULATIVE_FAULTS = (
    "ne s allume pas", "ne s allume plus", "aucun signe de vie", "does not power on",
    "no power", "gaat niet aan", "start niet", "keine funktion",
    "degat liquide", "dommage liquide", "oxydation", "liquide renverse", "water damage",
    "waterschade", "wasserschaden", "carte mere hs", "logic board", "logic board defect",
    "motherboard failure", "moederbord defect", "verrouille icloud", "icloud locked",
    "activation lock", "verrouillage d activation", "mdm lock", "bios locked",
    "hdmi hs", "hdmi kapot", "port hdmi casse", "hdmi kaputt", "hdmi port broken",
)
PART_ONLY = re.compile(
    r"^(?:boite(?: vide| seule)?|housse|coque|dock|chargeur|batterie|ecran|dalle|clavier|carte mere|"
    r"adapter|akku|accu|scherm|toetsenbord|oplader|lege doos|case|lcd|screen|charger|battery|"
    r"display|keyboard|replacement)\s+(?:de|pour|voor|for|fur|compatible)\b"
    r"|\b(?:boite vide|boite seule|lege doos|empty box|piece seule|only the box)\b"
)


DEFAULT_RULES = {
    "achat_max": 300.0,
    "marge_min": 100.0,
    "livraison": 4.50,            # envoi vers moi
    "protection_fixe": 0.70,      # protection acheteur Vinted
    "protection_pct": 0.05,
    "autres_frais": 0.0,          # ex. envoi au client, consommables
}

# Mots qui signalent une annonce « en panne » sans dire laquelle (FR/NL/EN/DE).
BROKEN_MARKERS = (
    "hs", "en panne", "panne", "defectueux", "defectueuse", "defaut",
    "ne fonctionne pas", "ne fonctionne plus", "fonctionne pas", "marche pas",
    "ne marche plus", "ne s allume pas", "ne s allume plus", "pour pieces",
    "pour piece", "a reparer", "reparer", "casse", "cassee", "kapot", "defect",
    "defecte", "werkt niet", "doet het niet", "voor onderdelen", "onderdelen",
    "te repareren", "broken", "faulty", "not working", "for parts",
    "defekt", "bastler",
)


def plain(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("'", " ").replace("’", " ")
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _has(text_plain: str, phrase: str) -> bool:
    phrase = plain(phrase)
    return bool(phrase) and f" {phrase} " in f" {text_plain} "


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def load_catalog(path=CATALOG_PATH):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    rules = {**DEFAULT_RULES, **(data.get("regles") or {})}
    models = [m for m in data.get("modeles", []) if isinstance(m, dict)]
    return {"regles": rules, "modeles": models}


def save_catalog(catalog, path=CATALOG_PATH):
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def fees(price, rules) -> float:
    return (float(rules["protection_fixe"]) + float(rules["protection_pct"]) * price
            + float(rules["livraison"]))


def max_offer(resale, parts, rules, margin=None):
    """Prix maximum à proposer pour garder la marge (arrondi à l'euro inférieur)."""
    if resale is None or parts is None:
        return None
    margin = float(rules["marge_min"] if margin is None else margin)
    ceiling = (float(resale) - float(parts) - float(rules["autres_frais"]) - margin
               - float(rules["livraison"]) - float(rules["protection_fixe"])) \
        / (1 + float(rules["protection_pct"]))
    return max(0, math.floor(ceiling))


def match_model(title_plain, models):
    """Modèle dont une variante figure dans le titre (la plus longue gagne),
    sans mot exclu. Renvoie (modèle, variante) ou (None, None)."""
    best = (None, None, 0)
    for model in models:
        if not model.get("actif", True):
            continue
        if any(_has(title_plain, word) for word in model.get("exclure", [])):
            continue
        for variant in model.get("variantes", []):
            if _has(title_plain, variant) and len(plain(variant)) > best[2]:
                best = (model, variant, len(plain(variant)))
    return best[0], best[1]


def match_faults(title_plain, model):
    """Panne reconnue par une expression exacte (« lecteur hs »), ou par un
    composant (« écran », « hdmi »…) accompagné d'un mot de panne
    (« hs », « kapot »…) : « Switch oled écran hs », « Ps5 hmdi hs »."""
    broken = broken_signal(title_plain)
    return [
        fault for fault in model.get("pannes", [])
        if any(_has(title_plain, word) for word in fault.get("mots", []))
        or (broken and any(_has(title_plain, part) for part in fault.get("composants", [])))
    ]


def broken_signal(title_plain) -> bool:
    return any(_has(title_plain, marker) for marker in BROKEN_MARKERS)


def is_fault_query(query, catalog=None) -> bool:
    """Reconnaît un contexte de panne, sans en déduire une panne confirmée."""
    text = plain(query)
    if broken_signal(text):
        return True
    models = (catalog or {}).get("modeles", [])
    return any(_has(text, cue) for model in models for fault in model.get("pannes", [])
               for cue in fault.get("mots", []) if len(plain(cue).split()) >= 2)


def evaluate(title, price, catalog, extra_text="", fault_search=False, open_discovery=True):
    """Évalue une annonce. Renvoie None si ce n'est pas une console à réparer
    de la liste, sinon un dict avec ``statut``.

    ``fault_search`` : l'annonce vient d'une recherche « modèle + hs/kapot… »
    dans la catégorie Consoles. Sans panne dans le titre, la panne est sans
    doute dans la description, que le catalogue ne montre pas : « À vérifier ».
    """
    rules, models = catalog["regles"], catalog["modeles"]
    text = plain(f"{title} {extra_text}")
    if PART_ONLY.search(plain(title)):
        return None
    model, variant = match_model(text, models)
    if model is None:
        # Discovery must not silently re-enable a disabled model or bypass
        # an explicit exclusion of an incompatible variant.
        if any(_has(text, alias) for row in models for alias in row.get("variantes", [])):
            return None
        price = _number(price)
        if not open_discovery or price is None or price > float(rules["achat_max"]):
            return None
        from repair_investigation import investigate_repair
        evidence = investigate_repair(title, extra_text)
        if not evidence:
            return None
        checks = evidence["checks"]
        return {
            "statut": A_VERIFIER, "modele": "Hors catalogue · référence à confirmer",
            "famille": evidence["family"] if evidence["family"] in {"mac", "pc", "console", "photo", "audio"} else "other",
            "decouverte": True,
            "verification": " ".join(checks), "enquete": evidence,
            "pannes": [row["label"] for row in evidence["faults"]],
            "manque": ["Référence exacte et panne à confirmer", "Prix livré de la pièce et revente comparable à vérifier"],
            "prix": price, "revente": None, "pieces": None,
            "frais": round(fees(price, rules) + float(rules["autres_frais"]), 2),
            "marge": None, "plafond": None, "marge_min": float(rules["marge_min"]),
        }
    faults = match_faults(text, model)
    described_only = not faults and not broken_signal(text) and fault_search
    if described_only and any(_has(text, cue) for cue in (
        "fonctionne parfaitement", "testé fonctionnel", "testée fonctionnelle",
        "100 fonctionnel", "werkt perfect", "werkt prima", "fully working", "works perfectly",
    )):
        return None
    if not faults and not broken_signal(text) and not described_only:
        return None                       # console en état de marche : hors mode
    price = _number(price)
    achat_max = float(rules["achat_max"])
    if price is None or price > achat_max:
        return None

    missing = []
    speculative = any(_has(text, phrase) for phrase in SPECULATIVE_FAULTS)
    if speculative:
        missing.append("Panne lourde ou verrouillage : diagnostic manuel, pas de prix plafond")
    resale = _number(model.get("revente_prudente"))
    if resale is None:
        missing.append("prix de revente prudent")
    if described_only:
        missing.append("panne seulement dans la description : la lire")
    elif not faults:
        missing.append("panne non identifiable dans le titre")
    part_costs = [_number(f.get("piece")) for f in faults]
    if faults and any(cost is None for cost in part_costs):
        missing.extend(f"prix de la pièce « {f.get('nom', '?')} »"
                       for f, cost in zip(faults, part_costs) if cost is None)
    if any(f.get("piece_disponible") is False for f in faults):
        missing.append("pièce indisponible")
    if len(faults) > 1:
        missing.append("plusieurs pannes : vérifier qu'elles se cumulent bien")

    known_parts = faults and all(cost is not None for cost in part_costs)
    parts = sum(part_costs) if known_parts else None
    total_fees = fees(price, rules) + float(rules["autres_frais"])
    margin = (resale - price - total_fees - parts
              if resale is not None and parts is not None else None)
    ceiling = max_offer(resale, parts, rules)
    if speculative:
        margin = ceiling = None

    if missing:
        status = A_VERIFIER
    elif margin >= float(rules["marge_min"]):
        status = AFFAIRE
    elif ceiling:
        status = A_NEGOCIER               # trop cher, mais un prix plafond existe
    else:
        return None                       # même gratuite, la marge n'y serait pas
    return {
        "statut": status,
        "modele": model.get("nom", variant),
        "famille": model.get("famille", "console"),
        "verification": model.get("verification", ""),
        "pannes": [f.get("nom", "?") for f in faults],
        "manque": missing,
        "prix": price,
        "revente": resale,
        "pieces": parts,
        "frais": round(total_fees, 2),
        "marge": round(margin, 2) if margin is not None else None,
        "plafond": ceiling,
        "marge_min": float(rules["marge_min"]),
    }


def search_queries(model):
    """Recherches ciblées : la variante principale + mots de panne FR/NL.
    Personnalisables avec la clé « recherches » du modèle."""
    custom = [q for q in model.get("recherches", []) if str(q).strip()]
    if custom:
        return custom
    variants = model.get("variantes", [])
    if not variants:
        return []
    main = variants[0]
    return [main, f"{main} hs", f"{main} kapot", f"{main} defect"]

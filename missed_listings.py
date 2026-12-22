"""« Le bot aurait dû la trouver » : diagnostic d'une annonce que tu as repérée.

Tu colles le lien d'une annonce intéressante que le bot n'a pas remontée. Le
script lit la page complète, la fait passer par CHAQUE étape du bot dans
l'ordre et dit où et pourquoi elle a été perdue :

  1. statut (déjà vendue ?)          5. produit reconnu
  2. recherches du bot qui la voient 6. rentabilité et prix plafond
  3. fraîcheur au moment du passage  7. analyse titre + description
  4. filtres de sécurité              8. modes « À réparer » et Découverte

Le résultat est ajouté à manquees.jsonl (affiché dans l'interface) et
l'annonce devient une « bonne piste » pour l'apprentissage.

Usage :  python missed_listings.py https://www.vinted.be/items/123456789
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MISSED_PATH = ROOT / "manquees.jsonl"
RESULT_MARKER = "@@RESULT@@"


def extract_item_id(text):
    match = re.search(r"(?:/items/)?(\d{8,13})", str(text or ""))
    return match.group(1) if match else None


def _plain(value):
    from listing_analysis import plain
    return plain(value)


def build_context():
    """Mêmes règles, catalogues et recherches que le scanner."""
    import vinted_api_light as bot
    import repair_mode as rm
    from discovery import ComparableIndex
    from id_clock import IdClock
    logging.disable(logging.WARNING)
    cfg = bot.load_json(bot.CONFIG_PATH, {})
    blacklist = bot.load_json(bot.BLACKLIST_PATH, {})
    bot.apply_confirmed_rejections(bot.CONFIRMED_REJECTIONS_PATH, blacklist)
    cfg["searches"] = bot.load_target_products()
    reference = bot.ReferenceCatalog.load(bot.PRICECHARTING_CATALOG_PATH)
    devices = bot.DeviceCatalog.load(bot.DEVICE_CATALOG_PATH)
    bot.apply_personal_filters(cfg, blacklist)
    rule_index = bot.build_rule_index(list(cfg["searches"]), cfg)
    cfg["_fuzzy_vocabulary"] = bot.build_rule_vocabulary(
        rule_index, bot.CONSOLE_ACCESSORY_TERMS | bot.GAME_ACCESSORY_TERMS
        | bot.PROTECTIVE_COVER_TERMS | bot.KNOWN_GAME_TITLE_TERMS | bot.EMPTY_PACKAGING_TERMS)
    queries = [s.get("query", "") for s in cfg["searches"]]
    queries += [s.get("query", "") for s in cfg.get("discovery_searches", [])]
    for source in (reference.discovery_searches(cfg.get("pricecharting_discovery_max_price", 300)),
                   devices.discovery_searches(cfg.get("device_catalog_discovery_max_price", 800)),
                   devices.precision_searches()):
        queries += [s.get("query", "") for s in source]
    queries += list(cfg.get("exploration_queries", bot.DEFAULT_EXPLORATION_QUERIES))
    repairs = rm.load_catalog()
    for model in repairs["modeles"]:
        if model.get("actif", True):
            queries += rm.search_queries(model)
    return {
        "bot": bot, "cfg": cfg, "blacklist": blacklist, "rule_index": rule_index,
        "reference": reference, "devices": devices, "repairs": repairs,
        "queries": sorted({q for q in queries if q}),
        "clock": IdClock(bot.ID_CLOCK_PATH),
        "comparables": ComparableIndex(bot.COMPARABLES_PATH),
    }


def covering_queries(title, description, queries):
    """Recherches du bot dont tous les mots sont dans l'annonce (Vinted cherche
    aussi dans la description : c'est une estimation)."""
    words = set(_plain(f"{title} {description}").split())
    return [q for q in queries if set(_plain(q).split()) <= words]


def diagnose(item_id, details, ctx, now=None):
    """Passe l'annonce par chaque étape du bot. Renvoie un dict sérialisable."""
    from listing_analysis import analyse
    import repair_mode as rm
    bot, cfg = ctx["bot"], ctx["cfg"]
    title = details.get("titre") or ""
    description = details.get("description") or ""
    price = details.get("prix")
    steps = []

    def step(name, ok, detail):
        steps.append({"etape": name, "ok": bool(ok), "detail": detail})
        return ok

    status = details.get("statut")
    manual = details.get("source") == "manuel"
    step("Statut", status in (None, "en_ligne"),
         {"vendue": "Déjà vendue", "reservee": "Réservée", "retiree": "Retirée ou introuvable",
          "en_ligne": "Toujours en vente",
          None: "Non vérifié (saisie manuelle)" if manual else "Statut illisible"}.get(status, status))

    covering = covering_queries(title, description, ctx["queries"])
    step("Recherches du bot", bool(covering),
         ("Probablement vue par : " + ", ".join(covering[:4])) if covering else
         "Aucune recherche du bot ne contient ces mots : le bot ne pouvait pas la voir.")

    # L'âge affiché par Vinted sur la page (« Il y a 11 heures ») est plus sûr
    # que l'estimation par le numéro d'annonce.
    age_h = details.get("age_heures")
    source = f"Vinted affiche « {details.get('ajoute')} »"
    if age_h is None:
        created = ctx["clock"].created_at(item_id, now=now)
        if created is not None:
            age_h = max(0.0, ((now or datetime.now(timezone.utc).timestamp()) - created) / 3600)
            source = "âge estimé d'après le numéro de l'annonce"
    snipe = float(cfg.get("max_listing_age_hours", 0.5))
    lead = float(cfg.get("lead_max_age_hours", 0) or 0)
    window = max(snipe, lead)
    if age_h is None:
        step("Fraîcheur", True, "Âge inconnu")
    elif age_h > window:
        step("Fraîcheur", False,
             f"Publiée il y a {age_h:.0f} h ({source}) : le bot ne garde les annonces que "
             f"{window:.0f} h (alerte jusqu'à {snipe * 60:.0f} min, piste jusqu'à {lead:.0f} h). "
             "Trop ancienne quand tu l'as trouvée, ou le bot ne passait pas sur ce produit à temps.")
    else:
        step("Fraîcheur", True,
             f"Publiée il y a {age_h:.1f} h ({source}) : dans la fenêtre du bot "
             f"({'alerte' if age_h <= snipe else 'piste'}).")

    blocked, group, hits, _ = bot.blacklist_check(title, description, ctx["blacklist"],
                                                  check_accessories=False)
    step("Filtres de sécurité", not blocked,
         f"Bloquée par « {', '.join(hits)} » ({group})" if blocked else "Aucun mot interdit")

    identity_search, identity_rule, identity_reason = bot.match_listing(
        title, bot.IDENTITY_PRICE, cfg, item_text=description, rule_index=ctx["rule_index"],
        reference_catalog=ctx["reference"], device_catalog=ctx["devices"])
    product = (identity_rule or {}).get("label")
    step("Produit reconnu", identity_rule is not None,
         f"Reconnue comme « {product} »" if identity_rule else
         (f"Refusée : {identity_reason}" if identity_reason else
          "Produit absent du catalogue du bot (ni règle, ni référence)"))

    margin = ceiling = None
    if identity_rule is not None and price:
        _, rule, _ = bot.match_listing(
            title, price, cfg, item_text=description, rule_index=ctx["rule_index"],
            reference_catalog=ctx["reference"], device_catalog=ctx["devices"])
        _, resale, _, margin, _, roi = bot.score_candidate(identity_rule, price, cfg)
        ceiling = bot.max_offer_price(identity_rule, cfg)
        if rule is None:
            step("Rentabilité", False,
                 f"Prix {price:.0f} € au-dessus de la limite de recherche du produit "
                 f"(prix plafond {ceiling} €, revente prudente {resale:.0f} €)")
        else:
            enough = (margin >= float(cfg.get("candidate_min_margin", 8))
                      and roi >= float(cfg.get("candidate_min_roi_pct", 20)))
            negotiate = float(cfg.get("negotiate_max_ratio", 0) or 0)
            near = bool(negotiate and ceiling and price <= ceiling * negotiate)
            step("Rentabilité", enough or near,
                 f"Marge prudente {margin:+.0f} € (ROI {roi:.0f} %), prix plafond {ceiling} €"
                 + ("" if enough else (" → aurait été « À négocier »" if near else
                                       " → marge trop faible selon la revente prudente du catalogue")))

    analysis = analyse(title, description, details.get("etat"), details.get("nb_photos"),
                       product=product)
    excluded = analysis["type"]["valeur"] in ("boite_vide", "pour_pieces") or (
        analysis["type"]["valeur"] == "accessoire" and
        str((identity_rule or {}).get("product_type", "")).upper() != "ACCESSORY")
    step("Analyse de l'annonce", not excluded and not analysis["doutes"],
         f"{analysis['type']['libelle']} · {analysis['fonctionnement']['libelle']} · "
         f"solidité des preuves {analysis['solidite']:.0%}"
         + (" · DOUTE : " + analysis["doutes"][0] if analysis["doutes"] else ""))

    repair = rm.evaluate(title, price, ctx["repairs"], extra_text=description) if price else None
    if repair:
        step("Mode À réparer", repair["statut"] == rm.AFFAIRE,
             f"{repair['statut']} — " + (", ".join(repair["manque"]) or f"marge {repair['marge']:+.0f} €"))
    found = ctx["comparables"].evaluate(item_id, title, price) if (price and not identity_rule) else None
    if not identity_rule:
        step("Radar Découverte", bool(found),
             f"{found['comparables']} annonces semblables, médiane {found['mediane']:.0f} €"
             if found else "Pas assez d'annonces semblables connues pour juger le prix")

    failed = next((s for s in steps if not s["ok"]), None)
    return {
        "item_id": item_id, "titre": title, "prix": price,
        "url": f"https://www.vinted.be/items/{item_id}",
        "image": (details.get("photos") or [""])[0],
        "etat": details.get("etat"), "description": description[:600],
        "produit": product, "marge": margin, "plafond": ceiling,
        "etapes": steps,
        "verdict": failed["etape"] if failed else "Aucun blocage trouvé",
        "explication": failed["detail"] if failed else
            "Toutes les étapes passent maintenant : le bot l'aurait remontée avec les réglages actuels.",
        "suggestion": suggestion(failed, covering, product),
        "analyse": analysis,
        "saisie_manuelle": manual,
        "diagnostique_le": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def suggestion(failed, covering, product):
    if failed is None:
        return "Rien à corriger."
    return {
        "Statut": "Annonce partie : la remonter plus vite demande des recherches plus fréquentes sur ce produit.",
        "Recherches du bot": "Ajouter ce produit dans produits_cibles.json ou un thème d'exploration.",
        "Fraîcheur": ("Faire tourner le scanner en continu (onglet Moteur) pour la voir dans sa "
                      "première heure, ou allonger lead_max_age_hours dans config.json."),
        "Filtres de sécurité": "Vérifier si le mot bloquant est justifié ici ; sinon l'assouplir dans blacklist.json.",
        "Produit reconnu": (f"Ajouter « {product} » ou une variante au catalogue." if product else
                            "Ajouter ce produit au catalogue (produits_cibles.json) avec sa revente prudente."),
        "Rentabilité": "La revente prudente du catalogue est peut-être trop basse pour ce produit : à ajuster.",
        "Analyse de l'annonce": "Le texte est ambigu : la lire en entier avant d'acheter.",
        "Mode À réparer": "Compléter le prix de pièce ou la revente dans l'onglet À réparer.",
        "Radar Découverte": "Le radar apprendra ce prix au fil des passages.",
    }.get(failed["etape"], "")


def record(result, path=MISSED_PATH):
    """Enregistre le diagnostic et apprend une « bonne piste »."""
    import learning
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False) + "\n")
    learning.record_decision(result["item_id"], "bonne_piste", {
        "source": "manquee", "title": result["titre"], "price": result["prix"],
        "product": result["produit"], "margin": result["marge"],
        "max_offer": result["plafond"], "url": result["url"],
        "time": result["diagnostique_le"],
    })


def manual_details(title, price, description="", condition=""):
    """Annonce décrite à la main, au même format que parse_item_page."""
    return {
        "titre": " ".join(str(title).split())[:200],
        "prix": float(price),
        "description": str(description or "").strip()[:4000],
        "etat": " ".join(str(condition or "").split())[:60] or None,
        "statut": None, "nb_photos": None, "photos": [],
        "source": "manuel",
    }


async def fetch_page(item_id):
    from playwright.async_api import async_playwright
    from item_status import item_url
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await (await browser.new_context(locale="fr-BE")).new_page()
            response = await page.goto(item_url(item_id), wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1.5)
            return (response.status if response else 0), await page.content()
        finally:
            await browser.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Diagnostic d'une annonce manquée")
    parser.add_argument("lien")
    parser.add_argument("--note", default="")
    # Saisie manuelle : quand Vinted refuse la page (HTTP 403), tu recopies le
    # titre, le prix et la description depuis l'appli. Rien n'est lu sur Vinted.
    parser.add_argument("--titre", default="")
    parser.add_argument("--prix", type=float, default=None)
    parser.add_argument("--description", default="")
    parser.add_argument("--etat", default="")
    args = parser.parse_args(argv)
    item_id = extract_item_id(args.lien)
    if not item_id:
        print("Lien d'annonce Vinted invalide.")
        return 2
    if args.titre.strip() and args.prix:
        print(f"Analyse de l'annonce {item_id} d'après ta saisie (page Vinted non lue).", flush=True)
        details = manual_details(args.titre, args.prix, args.description, args.etat)
    else:
        from item_details import parse_item_page
        print(f"Lecture de l'annonce {item_id}…", flush=True)
        status, page = asyncio.run(fetch_page(item_id))
        if status in (401, 403, 429):
            print(f"Vinted refuse l'accès (HTTP {status}). Recopie le titre, le prix et la "
                  "description de l'annonce dans « Saisie manuelle » pour l'analyser quand même.")
            return 2
        details = parse_item_page(page, status)
    print("Chargement des règles du bot…", flush=True)
    result = diagnose(item_id, details, build_context())
    result["note"] = args.note[:300]
    record(result)
    for s in result["etapes"]:
        print(f"{'✓' if s['ok'] else '✗'} {s['etape']} : {s['detail']}", flush=True)
    print(f"\nVerdict : {result['verdict']} — {result['explication']}", flush=True)
    print(RESULT_MARKER + json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

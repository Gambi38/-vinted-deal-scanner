"""Scanner ciblé du mode « À réparer ».

Au lieu de balayer tout le catalogue, il ne lit que les recherches des modèles
listés dans reparations.json (variante + « hs », « kapot », « defect »…),
avec le plafond d'achat (300 €) appliqué directement dans la recherche Vinted.
Chaque annonce est évaluée par repair_mode.evaluate, puis enregistrée dans
runtime_data/reparations.jsonl, que l'interface affiche.

Usage :
    python repair_scanner.py --once
    python repair_scanner.py --interval 300
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import repair_mode as rm
from id_clock import IdClock
from scanner_runtime import TokenBucketRateLimiter
from web_catalog import CATEGORY_CONSOLES, CatalogUnavailable, WebCatalog

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("VINTED_DATA_DIR", str(ROOT / "runtime_data"))).expanduser()
RESULTS_PATH = DATA_DIR / "reparations.jsonl"
SEEN_PATH = DATA_DIR / "reparations_vues.json"
SEEN_RETENTION = 14 * 86400

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(message)s",
                    datefmt="%H:%M:%S", stream=sys.stdout)
LOG = logging.getLogger("reparations")


def _price(value):
    if isinstance(value, dict):
        value = value.get("amount")
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _age_hours(item, now):
    created = item.get("created_at_ts")
    try:
        return max(0.0, (now - float(created)) / 3600) if created is not None else None
    except (TypeError, ValueError):
        return None


def load_seen():
    try:
        data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    limit = time.time() - SEEN_RETENTION
    return {k: v for k, v in data.items() if isinstance(v, (int, float)) and v >= limit}


def save_seen(seen):
    SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SEEN_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(seen), encoding="utf-8")
    tmp.replace(SEEN_PATH)


def plan_searches(catalog):
    """(requête, modèle) uniques, dans l'ordre de la liste."""
    plan, seen = [], set()
    for model in catalog["modeles"]:
        if not model.get("actif", True):
            continue
        for query in rm.search_queries(model):
            key = rm.plain(query)
            if key and key not in seen:
                seen.add(key)
                plan.append(query)
    return plan


def evaluate_items(items, catalog, seen, max_age_hours, now, stats, fault_search=False):
    """Évalue les annonces lues ; renvoie les lignes à enregistrer."""
    found = []
    for item in items:
        item_id = str(item.get("id", ""))
        if not item_id:
            continue
        stats["lues"] += 1
        if item_id in seen:
            stats["deja_vues"] += 1
            continue
        age = _age_hours(item, now)
        if age is not None and age > max_age_hours:
            stats["trop_anciennes"] += 1
            seen[item_id] = now
            continue
        seen[item_id] = now
        result = rm.evaluate(item.get("title", ""), _price(item.get("price")), catalog,
                             extra_text=item.get("status_message", ""),
                             fault_search=fault_search)
        if result is None:
            stats["hors_mode"] += 1
            continue
        stats[result["statut"]] = stats.get(result["statut"], 0) + 1
        found.append({
            **result,
            "id": item_id,
            "title": item.get("title", ""),
            "url": f"https://www.vinted.be/items/{item_id}",
            "image": (item.get("photo") or {}).get("url", ""),
            "age_minutes": round(age * 60) if age is not None else None,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
    return found


def notify(row):
    if row["statut"] != rm.AFFAIRE:
        return
    try:
        from watch_finder import send_ntfy
    except Exception:
        return
    send_ntfy(
        f"A REPARER {row['modele']} {row['prix']:.0f} EUR",
        f"{row['title']}\nPanne : {', '.join(row['pannes'])}\n"
        f"Marge estimée +{row['marge']:.0f} € | max à proposer {row['plafond']} €\n{row['url']}",
        row["url"], "high",
    )


async def run_cycle(reader, limiter, catalog, seen, max_age_hours):
    stats = {"lues": 0, "deja_vues": 0, "trop_anciennes": 0, "hors_mode": 0}
    price_to = float(catalog["regles"]["achat_max"])
    found = []
    for query in plan_searches(catalog):
        try:
            # Catégorie « Consoles » : écarte casques, coques et manettes à la source.
            items = await reader.read(query, price_to, 1, 50, limiter, {},
                                      catalog_ids=(CATEGORY_CONSOLES,))
        except CatalogUnavailable as exc:
            LOG.warning("%s — cycle interrompu, résultats déjà lus conservés.", exc)
            break
        found.extend(evaluate_items(items, catalog, seen, max_age_hours, time.time(), stats,
                                    fault_search=rm.is_fault_query(query)))
    if found:
        RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with RESULTS_PATH.open("a", encoding="utf-8") as handle:
            for row in found:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                notify(row)
                LOG.info("%s | %s | %.0f € | max %s € | %s", row["statut"], row["modele"],
                         row["prix"], row["plafond"] if row["plafond"] is not None else "?",
                         row["title"][:60])
    LOG.info("Cycle | %s annonces lues | %s déjà vues | %s trop anciennes | %s hors mode "
             "(console en état de marche ou hors liste) | %s affaire(s) | %s à négocier | "
             "%s à vérifier", stats["lues"], stats["deja_vues"], stats["trop_anciennes"],
             stats["hors_mode"], stats.get(rm.AFFAIRE, 0), stats.get(rm.A_NEGOCIER, 0),
             stats.get(rm.A_VERIFIER, 0))
    return stats


async def main_async(args):
    catalog = rm.load_catalog()
    searches = plan_searches(catalog)
    if not searches:
        LOG.error("Aucun modèle actif dans reparations.json.")
        return 1
    max_age = float(catalog["regles"].get("age_max_heures", args.max_age_hours))
    LOG.info("Mode À réparer | %s modèles | %s recherches | achat ≤ %.0f € | marge ≥ %.0f € | "
             "annonces de moins de %.0f h", sum(1 for m in catalog["modeles"] if m.get("actif", True)),
             len(searches), catalog["regles"]["achat_max"], catalog["regles"]["marge_min"], max_age)
    cfg = {"web_max_concurrency": 1}
    limiter = TokenBucketRateLimiter(capacity=2, refill_per_second=0.4,
                                     min_jitter=0.3, max_jitter=1.2, max_backoff=120)
    seen = load_seen()
    clock = IdClock(DATA_DIR / "horloge_ids.json")
    deadline = time.monotonic() + args.duration_minutes * 60
    failures = 0
    while True:
        try:
            async with WebCatalog("https://www.vinted.be", cfg, clock=clock) as reader:
                await run_cycle(reader, limiter, catalog, seen, max_age)
                failures = 0 if not reader.stopped else failures + 1
        except CatalogUnavailable as exc:
            failures += 1
            LOG.warning("%s", exc)
        save_seen(seen)
        if args.once or time.monotonic() >= deadline:
            return 0
        catalog = rm.load_catalog()               # modifications faites dans l'interface
        pause = min(1800, args.interval * (2 ** failures)) * random.uniform(0.85, 1.15)
        LOG.info("Prochain passage dans %.0f s", pause)
        await asyncio.sleep(pause)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scanner « À réparer »")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=300, help="Secondes entre deux passages")
    parser.add_argument("--duration-minutes", type=float, default=600)
    parser.add_argument("--max-age-hours", type=float, default=72)
    args = parser.parse_args(argv)
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

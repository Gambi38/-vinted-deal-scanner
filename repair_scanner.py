"""Scanner ciblé du mode « À réparer ».

Il alterne les familles et ne lit que les recherches des modèles
listés dans reparations.json (variante + « hs », « kapot », « defect »…),
avec le plafond d'achat configuré et un budget fixe de recherches par passage.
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
import math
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
SEEN_PATH = DATA_DIR / "reparations_vues_v2.json"  # ancien cache conservé, il incluait les rejets
SEEN_RETENTION = 14 * 86400
ROTATION_PATH = DATA_DIR / "reparations_rotation.json"
PASS_REPORT_PATH = DATA_DIR / "reparations_dernier_passage.json"
MAX_QUERIES_PER_PASS = 16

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
    """Read a site timestamp (numeric or ISO), without treating invalid dates as fresh."""
    from math import isfinite
    for created in (item.get("created_at_ts"), item.get("created_at")):
        if created is None or isinstance(created, bool):
            continue
        try:
            timestamp = float(created)
        except (TypeError, ValueError):
            try:
                dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                timestamp = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
            except (TypeError, ValueError, OverflowError, OSError):
                continue
        if timestamp > 100_000_000_000:  # Unix milliseconds
            timestamp /= 1000
        if isfinite(timestamp) and 0 < timestamp <= now + 60:
            return max(0.0, (now - timestamp) / 3600)
    return None


def prioritize_fresh_details(rows, budget):
    """Spend existing detail slots on recent ads, reserving at most one for an uncertain date."""
    recent, review = [], []
    for row in rows:
        (review if row.get("age_a_verifier") else recent).append(row)
    recent.sort(key=lambda row: (
        row.get("age_minutes") is None,
        row.get("age_minutes") if row.get("age_minutes") is not None else float("inf"),
        row.get("age_source") == "estimation",
    ))
    review.sort(key=lambda row: row.get("age_minutes", float("inf")))
    if review and budget >= 2:
        return recent[:budget-1] + review[:1] + recent[budget-1:]
    return recent


def load_seen():
    try:
        data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # Reconstituer uniquement les pistes réellement sauvegardées. L'ancien
        # cache mélangeait résultats et rejets ; ne pas réutiliser ses IDs.
        result = {}
        cutoff = time.time() - SEEN_RETENTION
        try:
            with RESULTS_PATH.open(encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                        observed = datetime.fromisoformat(row["time"].replace("Z", "+00:00")).timestamp()
                        if row.get("id") and observed >= cutoff:
                            result[str(row["id"])] = observed
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
        except OSError:
            pass
        return result
    limit = time.time() - SEEN_RETENTION
    return {k: v for k, v in data.items() if isinstance(v, (int, float)) and v >= limit}


def save_seen(seen):
    SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SEEN_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: v for k, v in seen.items() if not k.startswith("skip:")}), encoding="utf-8")
    tmp.replace(SEEN_PATH)


def plan_targets(catalog, family=None):
    """Plan déterministe alternant les familles ; catégorie consoles seulement pour consoles."""
    buckets = {}
    seen = set()
    for model in catalog["modeles"]:
        group = model.get("famille", "console")
        if not model.get("actif", True) or (family and group != family):
            continue
        for query in rm.search_queries(model):
            sig = (group, rm.plain(query))
            if sig[1] and sig not in seen:
                seen.add(sig)
                ids = (CATEGORY_CONSOLES,) if group == "console" else ()
                buckets.setdefault(group, []).append((query, ids))
    return [bucket[i] for i in range(max(map(len, buckets.values()), default=0))
            for bucket in buckets.values() if i < len(bucket)]


WIDE_REPAIR_QUERIES = (
    "en panne", "defect", "machine à café en panne", "robotstofzuiger defect",
    "pour pièces", "kapot", "tondeuse en panne", "boormachine defect",
    "ne fonctionne pas", "werkt niet", "machine à coudre en panne", "naaimachine defect",
    "écran cassé", "à réparer", "imprimante 3d defect", "versterker kapot",
    "appareil à réparer", "voor onderdelen", "aspirateur en panne", "projector defect",
    "appareil défectueux", "gaat niet aan", "vélo électrique en panne", "router defect",
    "cafetiere ne chauffe pas", "mandrin bloqué", "synthétiseur en panne", "koffiezetapparaat defect",
)
OPEN_QUERIES = {
    "all": WIDE_REPAIR_QUERIES,
    "pc": ("ordinateur portable en panne", "laptop kapot", "pc portable écran cassé", "laptop defect"),
    "mac": ("macbook en panne", "macbook defect", "macbook écran cassé", "macbook scherm kapot"),
    "console": ("console en panne", "spelconsole defect", "console écran cassé", "console voor onderdelen"),
    "audio": ("amplificateur en panne", "luidspreker defect", "casque ne fonctionne pas", "radio werkt niet"),
    "photo": ("appareil photo en panne", "camera defect", "appareil photo objectif bloqué", "fototoestel kapot"),
    "other": WIDE_REPAIR_QUERIES,
}


def open_repair_targets(catalog, family=None, offset=0, budget=MAX_QUERIES_PER_PASS):
    terms = OPEN_QUERIES[family or "all"]
    if family == "other":
        return rotate_targets([(q, ()) for q in terms], offset, budget), len(terms)
    # Reserve part of the existing budget for fault-first searches with no
    # product whitelist; keep known-model queries as the second lane.
    explore = rotate_targets([(q, ()) for q in terms], offset, min(6, budget))
    exact, total = balanced_targets(catalog, family, offset, budget - len(explore))
    return explore + exact, len(terms) + total


def balanced_targets(catalog, family=None, offset=0, budget=MAX_QUERIES_PER_PASS):
    """Réserver des places au modèle seul : le vendeur ne met pas toujours la panne dans le titre."""
    targeted = plan_targets(catalog, family)
    targeted = sorted(targeted, key=lambda target: not rm.is_fault_query(target[0], catalog))
    explicit = [row for row in targeted if rm.is_fault_query(row[0], catalog)]
    broad = [row for row in targeted if not rm.is_fault_query(row[0], catalog)]
    if family in (None, "pc"):
        broad[:0] = [(q, ()) for q in (
            "thinkpad t480", "thinkpad t490", "thinkpad t14", "dell latitude 5420",
            "hp elitebook 840 g8", "gl553vd", "gl703ge", "fx505dt",
        )]
    for model in catalog["modeles"]:
        group = model.get("famille", "console")
        aliases = model.get("variantes") or []
        if model.get("actif", True) and aliases and (not family or family == group):
            broad.append((aliases[0], (CATEGORY_CONSOLES,) if group == "console" else ()))
    def distinct(rows):
        unique = {}
        for q, ids in rows:
            unique.setdefault((rm.plain(q), ids), (q, ids))
        return list(unique.values())
    broad, explicit = distinct(broad), distinct(explicit)
    broad_count = min(len(broad), max(budget // 2, budget - len(explicit)))
    detailed_count = min(len(explicit), budget - broad_count)
    return (rotate_targets(broad, offset, broad_count) +
            rotate_targets(explicit, offset, detailed_count), len(broad) + len(explicit))


def plan_searches(catalog):
    return [query for query, _ in plan_targets(catalog)]


def _rotation_state():
    try:
        data = json.loads(ROTATION_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_rotation(state):
    ROTATION_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = ROTATION_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(ROTATION_PATH)


def rotate_targets(targets, offset, budget=MAX_QUERIES_PER_PASS):
    if not targets:
        return []
    offset %= len(targets)
    return (targets[offset:] + targets[:offset])[:budget]


def evaluate_items(items, catalog, seen, max_age_hours, now, stats, fault_search=False, min_price=None, family=None, open_discovery=True):
    """Évalue les annonces lues ; renvoie les lignes à enregistrer."""
    found = []
    for item in items:
        item_id = str(item.get("id", ""))
        if not item_id:
            continue
        stats["lues"] += 1
        price = _price(item.get("price"))
        if (price is None or price > catalog["regles"]["achat_max"]
                or (min_price is not None and price < min_price)):
            stats["hors_prix"] = stats.get("hors_prix", 0) + 1
            continue
        miss_key = f"skip:{int(bool(fault_search))}:{item_id}"
        if item_id in seen or miss_key in seen:
            stats["deja_vues"] += 1
            continue
        age = _age_hours(item, now)
        estimated = age is not None and item.get("created_estimated") is True
        needs_age_check = estimated and age > max_age_hours and open_discovery
        if age is not None and age > max_age_hours and (
                not needs_age_check or age > max_age_hours + 24):
            stats["trop_anciennes"] += 1
            if not estimated:
                seen[item_id] = now
            else:
                stats["anciennes_estimees"] = stats.get("anciennes_estimees", 0) + 1
                seen[miss_key] = now
            continue
        result = rm.evaluate(item.get("title", ""), price, catalog,
                             extra_text=item.get("description") or item.get("status_message", ""),
                             fault_search=fault_search, open_discovery=open_discovery)
        if result is None or (family and result.get("famille") != family):
            seen[miss_key] = now
            stats["hors_mode"] += 1
            continue
        if needs_age_check:
            stats["dates_a_verifier"] = stats.get("dates_a_verifier", 0) + 1
            seen[miss_key] = now
        else:
            seen[item_id] = now
        stats[result["statut"]] = stats.get(result["statut"], 0) + 1
        found.append({
            **result,
            "id": item_id,
            "title": item.get("title", ""),
            "url": f"https://www.vinted.be/items/{item_id}",
            "image": (item.get("photo") or {}).get("url", ""),
            "age_minutes": round(age * 60) if age is not None else None,
            "age_source": "estimation" if estimated else "site" if age is not None else "inconnue",
            "age_a_verifier": needs_age_check,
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


def _unverified_listing(row, reason, status="inconnue"):
    return {**row, "statut": rm.A_VERIFIER, "marge": None, "plafond": None,
            "disponibilite": status,
            "manque": list(dict.fromkeys([*(row.get("manque") or []), reason]))}


async def investigate_candidates(rows, reader, limiter, catalog, budget, min_price=None, max_age_hours=None):
    """Relit quelques fiches retenues sans extrapoler sur celles qui n'ont pas été confirmées."""
    if not budget or not rows:
        return rows, 0
    from item_details import parse_item_page

    kept = []
    checked = 0
    for row in prioritize_fresh_details(rows, budget):
        if checked >= budget or getattr(reader, "stopped", None):
            if not row.get("age_a_verifier"):
                kept.append(_unverified_listing(row, "Fiche non relue sur ce passage"))
            continue
        checked += 1
        status, page = await reader.item_page(row["id"], limiter)
        if not status or status in (401, 403, 429):
            if not row.get("age_a_verifier"):
                kept.append(_unverified_listing(row, "Fiche inaccessible : disponibilité non confirmée"))
            continue
        details = parse_item_page(page, status)
        if details["statut"] in {"vendue", "reservee", "retiree"}:
            continue
        live_age = details.get("age_heures")
        if max_age_hours is not None and live_age is not None and live_age > max_age_hours:
            continue
        if row.get("age_a_verifier") and (live_age is None or details["statut"] != "en_ligne"):
            continue
        if live_age is not None:
            row = {**row, "age_minutes": round(live_age * 60), "age_source": "fiche",
                   "age_a_verifier": False}
        description = str(details.get("description") or "")[:1600]
        live_title = str(details.get("titre") or "").strip()
        real_price = _price(details.get("prix"))
        if min_price is not None and real_price is not None and real_price < min_price:
            continue
        title_conflict = bool(live_title and rm.plain(live_title) != rm.plain(row["title"]))
        if title_conflict:
            # Do not blend title-based identity from different versions.
            kept.append(_unverified_listing(row, "Titre différent sur la fiche : " + live_title[:140],
                                            details["statut"]))
            continue
        revised = rm.evaluate(row["title"], real_price if real_price is not None else row["prix"], catalog,
                              extra_text=description, fault_search=(row.get("statut")==rm.A_VERIFIER and not description),
                              open_discovery=bool(row.get("decouverte")))
        if revised is None:
            continue
        merged = {**row, **revised, "disponibilite": details["statut"],
                  "description_lue": bool(description)}
        if details["statut"] != "en_ligne" or real_price != row["prix"]:
            reason = ("Disponibilité non confirmée" if details["statut"] != "en_ligne"
                      else "Prix de la fiche non confirmé" if real_price is None
                      else "Prix catalogue différent de la fiche")
            merged = _unverified_listing(merged, reason, details["statut"])
        kept.append(merged)
    return kept, checked


async def run_cycle(reader, limiter, catalog, seen, max_age_hours, min_price=None, *, targets=None, persist_pass=False, family=None, open_discovery=True, detail_budget=0):
    stats = {"lues": 0, "deja_vues": 0, "trop_anciennes": 0, "hors_mode": 0, "hors_prix": 0}
    price_to = float(catalog["regles"]["achat_max"])
    found = []
    stats["recherches_terminees"] = 0
    for query, category_ids in (plan_targets(catalog) if targets is None else targets):
        try:
            items = await reader.read(query, price_to, 1, 50, limiter, {},
                                      catalog_ids=category_ids)
            stats["recherches_terminees"] += 1
        except CatalogUnavailable as exc:
            stats["interrompu"] = True
            LOG.warning("%s — cycle interrompu, résultats déjà lus conservés.", exc)
            break
        found.extend(evaluate_items(items, catalog, seen, max_age_hours, time.time(), stats,
                                    fault_search=rm.is_fault_query(query, catalog), min_price=min_price,
                                    family=family, open_discovery=open_discovery))
    if detail_budget:
        before = len(found)
        pending = {row["id"] for row in found if row.get("age_a_verifier")}
        found, checked = await investigate_candidates(found, reader, limiter, catalog, detail_budget,
                                                       min_price, max_age_hours)
        stats["fiches_relues"] = checked
        stats["fiches_ecartees"] = before - len(found)
        renewed = [row for row in found if row["id"] in pending and row.get("age_source") == "fiche"]
        stats["pistes_recuperees_date"] = len(renewed)
        for row in renewed:
            seen[row["id"]] = time.time()
        for key in (rm.AFFAIRE, rm.A_NEGOCIER, rm.A_VERIFIER):
            stats[key] = sum(row["statut"] == key for row in found)
    else:
        found = [row for row in found if not row.get("age_a_verifier")]
    if found:
        RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with RESULTS_PATH.open("a", encoding="utf-8") as handle:
            for row in found:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                notify(row)
                LOG.info("%s | %s | %.0f € | max %s € | %s", row["statut"], row["modele"],
                         row["prix"], row["plafond"] if row["plafond"] is not None else "?",
                         row["title"][:60])
    LOG.info("Cycle | %s annonces lues | %s déjà vues | %s trop anciennes | %s hors prix | %s hors mode "
             "(appareil en état de marche ou hors liste) | %s affaire(s) | %s à négocier | "
             "%s à vérifier", stats["lues"], stats["deja_vues"], stats["trop_anciennes"],
             stats["hors_prix"], stats["hors_mode"], stats.get(rm.AFFAIRE, 0), stats.get(rm.A_NEGOCIER, 0),
             stats.get(rm.A_VERIFIER, 0))
    report = {
        "kind": "repair_pass", "completed": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "planned": len(targets if targets is not None else plan_targets(catalog)), **stats,
    }
    # Keep the last real pass visible after a dashboard restart. Fixture
    # runners can opt out via persist_pass=False.
    if persist_pass:
        PASS_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PASS_REPORT_PATH.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        tmp.replace(PASS_REPORT_PATH)
    print("@@RESULT@@" + json.dumps(report, ensure_ascii=False), flush=True)
    return stats


def apply_price_limits(catalog, max_price=None, min_margin=None):
    """Les filtres d'une session resserrent les règles sans modifier le catalogue."""
    rules = dict(catalog["regles"])
    if max_price is not None:
        rules["achat_max"] = min(float(rules["achat_max"]), max_price)
    if min_margin is not None:
        rules["marge_min"] = max(float(rules["marge_min"]), min_margin)
    return {**catalog, "regles": rules}


async def main_async(args):
    catalog = apply_price_limits(rm.load_catalog(), args.max_price, args.min_margin)
    searches, _ = open_repair_targets(catalog, args.family) if not args.known_only else (plan_targets(catalog, args.family), 0)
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
    state = _rotation_state()
    scope = ("mix_" if args.known_only else "open_") + (args.family or "all")
    offset = state.get(scope, 0)
    if not isinstance(offset, int) or offset < 0:
        offset = 0
    while True:
        max_age = float(catalog["regles"].get("age_max_heures", args.max_age_hours))
        if args.min_price is not None and args.min_price > catalog["regles"]["achat_max"]:
            LOG.error("Le prix minimum dépasse le plafond du catalogue.")
            return 2
        cycle_ok = False
        try:
            async with WebCatalog("https://www.vinted.be", cfg, clock=clock) as reader:
                plan = balanced_targets if args.known_only else open_repair_targets
                selected, coverage = plan(catalog, args.family, offset, budget=MAX_QUERIES_PER_PASS - (0 if args.known_only else 4))
                if not selected:
                    return 0
                LOG.info("Rotation %s : %s recherche(s) ce passage sur %s (modèles seuls et pannes)",
                         scope, len(selected), coverage)
                eligible = catalog if not args.family else {
                    **catalog, "modeles": [m for m in catalog["modeles"] if m.get("famille", "console") == args.family],
                }
                stats = await run_cycle(reader, limiter, eligible, seen, max_age, args.min_price, targets=selected, persist_pass=True, family=args.family, open_discovery=not args.known_only, detail_budget=0 if args.known_only else 4)
                if stats["recherches_terminees"]:
                    step = max(1, stats["recherches_terminees"] // 2)
                    if not args.known_only and args.family == "other":
                        step = stats["recherches_terminees"]
                    offset = (offset + step) % max(coverage, 1)
                    _save_rotation({**_rotation_state(), scope: offset})
                cycle_ok = bool(stats["recherches_terminees"] and not stats.get("interrompu")
                                and not reader.stopped)
                failures = 0 if cycle_ok else failures + 1
        except CatalogUnavailable as exc:
            failures += 1
            LOG.error("%s", exc)
        if not cycle_ok:
            LOG.error("Passage non terminé : zéro résultat ne prouve pas l'absence de pistes.")
        save_seen(seen)
        seen = {key: value for key, value in seen.items() if not key.startswith("skip:")}
        if args.once or time.monotonic() >= deadline:
            return 0 if cycle_ok else 1
        catalog = apply_price_limits(rm.load_catalog(), args.max_price, args.min_margin)
        pause = min(1800, args.interval * (2 ** failures)) * random.uniform(0.85, 1.15)
        LOG.info("Prochain passage dans %.0f s", pause)
        await asyncio.sleep(pause)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scanner « À réparer »")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=300, help="Secondes entre deux passages")
    parser.add_argument("--duration-minutes", type=float, default=600)
    parser.add_argument("--max-age-hours", type=float, default=72)
    parser.add_argument("--min-price", type=float)
    parser.add_argument("--max-price", type=float)
    parser.add_argument("--min-margin", type=float)
    parser.add_argument("--family", choices=rm.FAMILIES)
    parser.add_argument("--known-only", action="store_true")
    args = parser.parse_args(argv)
    for name in ("min_price", "max_price", "min_margin"):
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or value < 0 or value > 10000
                                  or (name == "max_price" and value == 0)):
            parser.error(f"--{name.replace('_', '-')} invalide")
    if args.min_price is not None and args.max_price is not None and args.min_price > args.max_price:
        parser.error("--min-price ne peut pas dépasser --max-price")
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

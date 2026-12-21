"""Offline deterministic replay; no live data, processes, notifications or files."""
import argparse
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from unittest.mock import patch

NOW = 2_000_000_000
# Labels are intentional oracle values, not generated from the implementation.
# state: stock, sold, reserved, missing, unavailable/unknown.
# Title-only catalog is separated from late-arriving full-page evidence.
CASES = (
    (101, "Nintendo Switch OLED blanche", 90, 8, "stock", "Console testee, fonctionne parfaitement", "alert"),
    (102, "Nintendo Switch OLED blanche", 89, 10, "stock", "Console complete et fonctionnelle", "alert"),
    (103, "Nintendo Switch OLED edition Zelda", 245, 9, "stock", "Fonctionne parfaitement", "none"),
    (104, "Nintendo Switch OLED blanche", 199, 16, "stock", "Fonctionne parfaitement", "none"),
    (105, "Nintendo Switch OLED blanche", 81, 120, "stock", "Console fonctionnelle", "lead"),
    (106, "Nintendo Switch OLED blanche", 79, 205, "sold", "Vendue", "none"),
    (107, "Nintendo Switch OLED blanche", 85, 7, "sold", "Vendue", "none"),
    (108, "Nintendo Switch OLED blanche", 88, 14, "reserved", "Reservee", "none"),
    (109, "Nintendo Switch OLED blanche", 92, 22, "missing", "", "none"),
    (110, "Nintendo Switch OLED blanche", 91, 13, "unknown", "A tester, non testee", "review"),
    (111, "Nintendo Switch OLED blanche", 95, 14, "stock", "Boite vide sans console", "none"),
    (112, "Nintendo Switch OLED blanche", 96, 20, "stock", "Console HS, ne fonctionne pas", "none"),
    (113, "Nintendo Switch OLED blanche", 91, 19, "stock", "Console non testee, aucun chargeur pour la tester", "review"),
    (114, "Coque Nintendo Switch OLED blanche", 12, 8, "stock", "Coque de protection seule", "none"),
    (115, "Nintendo Switch OLED blanche", 80, 3200, "stock", "Fonctionne parfaitement", "none"),
    (116, "Nintendo Switch OLED blanche", 80, None, "stock", "Fonctionne parfaitement", "none"),
    (117, "Sony Alpha a6000 appareil photo", 120, 6, "stock", "Boitier complet, fonctionne", "discovery"),
    (118, "Sony Alpha a6000 appareil photo", 275, 11, "stock", "Boitier complet", "none"),
    (119, "Housse Sony Alpha a6000 appareil photo", 45, 12, "stock", "Etui seul", "none"),
    (120, "Sony Alpha a6000 appareil photo", 40, 13, "stock", "", "none"),
    (121, "Canon EOS 1300D appareil photo", 95, 9, "stock", "Boitier complet", "none"),
    (122, "Lot de 8 jeux", 18, 19, "stock", "Lot Xbox 360 / PS3", "none"),
    (123, "Elden Ring PS5", 10, 18, "stock", "Jeu fonctionnel", "alert"),
    (124, "Elden Ring PS5", 24, 19, "stock", "Jeu fonctionnel", "none"),
    (125, "Boite seule Elden Ring PS5", 8, 24, "stock", "Sans le jeu", "none"),
    (126, "PS5 DualSense Controller Halter", 5, 23, "stock", "Support seul", "none"),
    (127, "Nintendo Switch OLED blanche", 77, 121, "unknown", "Non testee", "review"),
    (128, "Nintendo Switch OLED blanche", 93, 139, "reserved", "En attente", "none"),
    # A cached catalogue can lag the actual page; details must win.
    (129, "Nintendo Switch OLED blanche", 87, 7, "stock", "Console testee fonctionnelle", "lead"),
    (130, "Nintendo Switch OLED blanche", 89, 8, "stock", "Console testee fonctionnelle", "none"),
)

def fixture(item_id, title, price, minutes):
    return {"id": str(item_id), "title": title, "price": {"amount": str(price)},
            "created_at_ts": None if minutes is None else NOW-minutes*60,
            "user": {"rating_out_of_5": 4.8}, "view_count": 0, "favourite_count": 0}

def page(title, price, state, description):
    if state == "missing":
        return 404, ""
    flags = {
        "stock": {"is_closed": False, "can_buy": True},
        "reserved": {"is_closed": False, "is_reserved": True, "can_buy": False},
        "sold": {"is_closed": True, "can_buy": False},
        "unknown": {},
    }[state]
    product = {"@type": "Product", "name": title, "description": description,
               "offers": {"price": price, "itemCondition": "UsedCondition"}}
    return 200, '<script type="application/ld+json">'+json.dumps(product)+'</script>'+json.dumps(flags)

class Reader:
    stopped = None
    def __init__(self):
        self.by_id = {str(i): page(t, p, s, d) for i, t, p, _, s, d, _ in CASES}
        self.read_count = 0
        # Independently sourced values, as if returned by the item detail page.
        status, html = self.by_id["129"]
        flight = {"code":"upload_date","data":{"title":"Added","value":"Il y a 2 heures"}}
        self.by_id["129"] = status, html + json.dumps(flight, separators=(",",":")).replace('"', chr(92)+'"')
        self.by_id["130"] = page("Nintendo Switch OLED blanche",245,"stock","Console testee fonctionnelle")

    async def item_page(self, item_id, limiter):
        self.read_count += 1
        return self.by_id[str(item_id)]

def rules():
    return [
        {"name": "Switch", "query": "switch oled", "category": "CONSOLE",
         "product_type": "CONSOLE", "price_to": 225, "rules": [{
             "label": "Nintendo Switch OLED", "product_type": "CONSOLE",
             "must_contain": ["switch", "oled"], "resale_low": 210, "resale_high": 235,
             "market_avg": 220, "min_margin": 50, "demand_score": 8, "max_buy_ratio": .85,
         }]},
        {"name": "Elden Ring", "query": "elden ring ps5", "category": "JEU_PS5",
         "product_type": "GAME", "price_to": 19, "rules": [{
             "label": "Elden Ring PS5", "product_type": "GAME", "platform_any": ["ps5"],
             "must_contain": ["elden ring", "ps5"], "resale_low": 30, "resale_high": 34,
             "market_avg": 34, "min_margin": 8, "demand_score": 8, "max_buy_ratio": .6,
         }]},
    ]

def metrics(expected, actual, label, universe=None):
    universe = tuple(expected) if universe is None else tuple(universe)
    tp = sum(expected[n] == label and actual[n] == label for n in universe)
    fp = sum(expected[n] != label and actual[n] == label for n in universe)
    fn = sum(expected[n] == label and actual[n] != label for n in universe)
    return {"tp": tp, "fp": fp, "fn": fn,
            "precision": round(tp/(tp+fp), 4) if tp+fp else None,
            "recall": round(tp/(tp+fn), 4) if tp+fn else None}

async def scanner_replay(bot, discovery):
    cfg = {"catalog_per_page": 50, "max_items_per_search": 50,
           "snipe_mode": False, "max_listing_age_hours": .5, "lead_max_age_hours": 24,
           "reject_unknown_listing_age": True, "detail_reads_per_cycle": 99,
           "strict_product_type": True, "min_demand_score": 1,
           "min_candidate_score": 5, "candidate_min_margin": 8,
           "candidate_min_roi_pct": 20, "shipping_estimate": 4.5,
           "buyer_protection_estimate": {"fixed": .7, "pct": .05}}
    searches = rules()
    idx = bot.build_rule_index(searches, cfg)
    index = discovery.ComparableIndex()
    # Comparable asking prices from a separate synthetic prior snapshot.
    for j, p in enumerate((290, 300, 305, 310, 315, 320, 330)):
        index.add(str(300+j), "Sony Alpha a6000 appareil photo", p, query="photo", now=NOW-1000)
    # This intentionally stresses an overpriced known item rediscovered as
    # an apparent deal vs inflated market asking prices.
    for j, p in enumerate((450, 455, 460, 466, 470, 475, 490)):
        index.add(str(400+j), "Nintendo Switch OLED edition Zelda", p, query="switch", now=NOW-1000)
    items = [fixture(i,t,p,m) for i,t,p,m,_,_,_ in CASES]
    # One duplicate must not become two financial/notification rows.
    items.insert(3, items[0].copy())
    async def catalogue(*args, **kwargs):
        return items
    frozen = datetime.fromtimestamp(NOW, timezone.utc)
    age_fn = bot.listing_age_hours
    stats, discoveries, seen, meta = defaultdict(int), [], set(), {}
    reader = Reader()
    with patch.object(time, "time", return_value=NOW), patch.object(bot, "catalog_items", catalogue), patch.object(
            bot, "listing_age_hours", side_effect=lambda value, now=None: age_fn(value, now or frozen)):
        rows = await bot.scan_search({"name":"Replay","query":"offline"}, cfg, {}, seen, meta,
             None, None, "https://offline.invalid", {}, stats, rule_index=idx,
             comparables=index, discoveries=discoveries)
    before_details = len(rows)
    await bot.enrich_with_details(rows, reader, None, cfg, stats)
    # Use real selection; keep this fixture uncapped so a miss is not explained
    # by unrelated notification quota. Never call append_alert or ntfy_send.
    selected = bot.select_diverse_candidates([r for r in rows if not r.get("_lead")], 50, 50)
    expected = {str(i): gold for i, _, _, _, _, _, gold in CASES}
    actual = dict.fromkeys(expected, "none")
    for d in discoveries: actual[d["id"]] = "discovery"
    for r in rows:
        k = str(r["item_id"])
        status = r.get("statut")
        actual[k] = {"PISTE":"lead", "A_NEGOCIER":"negotiate", "A_VERIFIER":"review"}.get(status, "none")
    for r in selected:
        k = str(r["item_id"])
        actual[k] = "review" if r.get("statut") == "A_VERIFIER" else "alert"
    mismatches = [{"id": str(i),"title": t,"price": p,"minutes": m,"page_state": s,"expected": g,
                   "actual": actual[str(i)]} for i,t,p,m,s,d,g in CASES if actual[str(i)]!=g]
    categories = {
        "overpriced": [103,104,118,124],
        "ambiguous": [110,113,127],
        "expired_or_unknown_age": [115,116],
        "unavailable": [106,107,108,109,128],
        "historical_style": [122,123,124,125,126],
        "catalog_detail_disagreement": [129,130],
    }
    return {"fixture_cases": len(CASES), "dedup_examined": stats["items_examined"],
            "candidates_before_details": before_details,
            "detail_reads": reader.read_count, "dropped_after_details": stats["dropped_after_details"],
            "exact_cases_passed": len(CASES)-len(mismatches),
            "metrics": {k:metrics(expected, actual, k) for k in ("alert","lead","discovery","review")},
            "subsets": {k: {"total": len(v), "passed": sum(expected[str(n)]==actual[str(n)] for n in v),
                            "unexpected_promotion_ids": [str(n) for n in v if expected[str(n)]!=actual[str(n)]
                                                        and actual[str(n)] in ("alert","discovery")]} for k,v in categories.items()},
            "mismatches": mismatches}

def velocity_replay(velocity, item_status):
    v=velocity.SalesVelocity(fast_minutes=30)
    # First pass rows include a known old anchor, so disappearance detection
    # is distinguished from inventory pagination and unknown lookup.
    original = [{"id": str(i),"created": NOW-age*60,"price":90,"title":"Synthese"}
                for i,age in ((201,4),(202,5),(203,65),(204,8),(205,9),(206,10),(207,90))]
    v.observe("offline", original, now=NOW)
    vanished = v.observe("offline", [original[-1]], now=NOW+300)
    pending_before = v.pending_checks(20)
    examples = {201: "stock", 202:"sold", 203:"sold", 204:"reserved", 205:"missing", 206:"unknown"}
    for i, s in examples.items():
        code, h = page("Synthese", 90, s, "")
        v.confirm(str(i), item_status.parse_item_status(h, code), now=NOW+360)
    actual = {int(e["id"]):(e["status"], e["fast"]) for e in v.events}
    expected = {201:(item_status.ONLINE,False),202:(item_status.SOLD,True),203:(item_status.SOLD,False),
                204:(item_status.RESERVED,False),205:(item_status.REMOVED,False),206:(velocity.UNKNOWN_EVENT,False)}
    return {"vanished":len(vanished), "queued_before_confirmation":len(pending_before),
            "pending_after_confirmation":v.pending_checks(20),
            "exact_cases_passed":sum(expected[i]==actual.get(i) for i in expected),
            "total":len(expected), "status_and_fast":actual}

def repair_replay(rs, rm):
    if not hasattr(rs, 'apply_price_limits'):
        return {'pass': False, 'supported': False, 'reason':'Repair price filter API absent in this revision'}
    cat = {"regles": dict(rm.DEFAULT_RULES), "modeles": [{"nom":"PS5","actif":True,
           "variantes":["ps5","playstation 5"],"exclure":["digital","manette","jeu"],
           "revente_prudente":350,"pannes":[{"nom":"Lecteur HS","mots":["lecteur hs","lezer kapot"],"piece":70},
                                          {"nom":"HDMI","mots":["hdmi hs"],"piece":25}]}]}
    cat = rs.apply_price_limits(cat, max_price=200, min_margin=125)
    rows = [fixture(301,"PS5 lecteur HS",25,5), fixture(302,"PS5 lecteur HS",50,6),
            fixture(303,"PS5 lecteur HS",200,7), fixture(304,"PS5 lecteur HS",201,8),
            fixture(305,"PS5 en panne",85,9), fixture(306,"PS5 lecteur HS et hdmi hs",90,10),
            fixture(307,"PS5 lecteur HS",90,99*60), fixture(308,"Manette PS5 HS",60,12)]
    seen, stats = {}, defaultdict(int)
    out = rs.evaluate_items(rows,cat,seen,72,NOW,stats,min_price=40)
    expected = {"302": rm.AFFAIRE, "303": rm.A_NEGOCIER, "305":rm.A_VERIFIER, "306":rm.A_VERIFIER}
    actual = {r["id"]:r["statut"] for r in out}
    second = rs.evaluate_items(rows,cat,seen,72,NOW,stats,min_price=40)
    return {"expected":expected,"actual":actual,"pass":actual==expected and not second
            and not {"301","304"}.intersection(seen),"repeated_rows":len(second),
            "out_of_range_seen":sorted({"301","304"}.intersection(seen))}

def main():
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--strict", action="store_true", help="Exit 1 on benchmark gaps.")
    ns = parser.parse_args()
    sys.path.insert(0,str(ns.repo.resolve()))
    def forbidden(*args, **kwargs):
        raise AssertionError("Unexpected network attempt in offline scanner replay")
    with asyncio.Runner() as runner, tempfile.TemporaryDirectory(prefix="vinted-benchmark-") as directory, patch.dict(
            os.environ,{"VINTED_DATA_DIR": directory}, clear=False), patch.object(
            socket.socket,"connect",forbidden),patch.object(socket.socket,"connect_ex",forbidden),patch.object(
            socket,"getaddrinfo",forbidden):
        import vinted_api_light as bot
        import discovery, velocity, item_status, repair_scanner, repair_mode
        assert bot.DATA_DIR.resolve()==Path(directory).resolve()
        started=time.perf_counter()
        scan=runner.run(scanner_replay(bot,discovery))
        result={"scanner":scan, "availability":velocity_replay(velocity,item_status),
                "repair":repair_replay(repair_scanner,repair_mode),
                "elapsed_ms":round((time.perf_counter()-started)*1000,1)}
        print(json.dumps(result,ensure_ascii=True,indent=2))
    if ns.strict and (scan["mismatches"] or not result["repair"]["pass"] or
                      result["availability"]["total"]!=result["availability"]["exact_cases_passed"]):
        raise SystemExit(1)

if __name__=="__main__":
    main()

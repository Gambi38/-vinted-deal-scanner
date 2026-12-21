"""Rejoue les anciennes alertes refusées (historique_annonces.jsonl).

Chaque annonce de l'historique est un faux positif : produit dérivé, boîte
seule, pièce détachée, autre jeu de la même série… Le bot ne doit plus en
faire une alerte. Les vraies affaires jamais validées sont listées à part et
doivent, elles, rester détectées.
"""
import json
import logging
import unittest
from pathlib import Path

import vinted_api_light as bot

HISTORY_PATH = Path(__file__).resolve().parent / "historique_annonces.jsonl"

# Anciennes alertes « non validées » qui sont en réalité de bonnes affaires :
# jeu PS5 complet à 10 € revendu ~30 €.
REAL_DEALS_IN_HISTORY = {
    "9858362606",  # Elden Ring ps5 — 10 €
    "9858258338",  # Jogo PS5 Gran Turismo 7 — 10 €
}

# Annonces légitimes proches des nouveaux filtres : elles doivent passer.
MUST_STAY_DETECTED = [
    ("Elden Ring PS5 comme neuf", 10.0),
    ("Elden Ring ps5 version FR", 12.0),
    ("Zelda Skyward Sword HD Nintendo Switch", 12.0),
    ("Super Smash Bros Ultimate Switch jeu uniquement, pas de boîte", 10.0),
    ("Super Smash Bros Ultimate Switch jeu seul sans boîte", 10.0),
]


# Faux positifs relevés en conditions réelles depuis l'interface.
LIVE_FALSE_POSITIVES = [
    ("Lot de 8 Jeux", 18.0),   # 18/12/2026 : lot Xbox 360 / PS3 pris pour un lot Switch
    # 18/12/2026 : supports et stations de charge pris pour des manettes DualSense.
    ("Suporte para comando PS5 dualsense", 15.0),
    ("PS5 DualSense Controller Halter – 3D gedruckt", 5.0),
    ("Base ricarica dualsense PlayStation 5", 20.0),
    ("Porta controller Dual Sense", 15.0),
    ("Porta Joystick PS5 DualSense – Stand Gaming Black & Gold", 20.0),
    ("Base di Ricarica Doppia per Controller PS5 DualSense – Con", 6.0),
    ("Soporte Mando PS5 GTA VI Vice City Expositor DualSense Set", 16.0),
    ("Soporte mando PS5 GTA VI coche morado Vice City DualSense", 12.0),
    # 18/12/2026 : jeu DS pris pour une console 2DS (liste de compatibilité).
    ("Leçons de cuisine – Nintendo DS / 3DS / 2DS", 4.9),
    # 18/12/2026, relevés dans les alertes et pistes du jour :
    ("Adesivi per dualsens effetto carbonio", 7.0),
    ("Kit adesivi per dualsens effetto carbonio", 7.0),
    ("Kit 2 Batterie Ricaricabili 6200mWh + Caricatore Controller Xbox Series", 12.0),
    ("Porte-clé cartouche N64 Zelda Ocarina of time gold", 6.0),
    ("McDonald's jouet Happy Meal Mario Kart 8 Deluxe", 5.0),
    ("Crisis Core: Final Fantasy VII Reunion", 9.8),
]

# Vraies manettes qui doivent toujours passer.
REAL_CONTROLLERS = [   # sous le plafond d'achat de la règle (27 €)
    ("Manette PS5 DualSense blanche", 20.0),
    ("Manette DualSense PS5 Midnight Black comme neuve", 22.0),
]


def _build_context():
    cfg = bot.load_json(bot.CONFIG_PATH, {})
    blacklist = bot.load_json(bot.BLACKLIST_PATH, {})
    bot.apply_confirmed_rejections(bot.CONFIRMED_REJECTIONS_PATH, blacklist)
    cfg["searches"] = bot.load_target_products()
    bot.apply_personal_filters(cfg, blacklist)
    rule_index = bot.build_rule_index(list(cfg["searches"]), cfg)
    cfg["_fuzzy_vocabulary"] = bot.build_rule_vocabulary(
        rule_index,
        bot.CONSOLE_ACCESSORY_TERMS | bot.GAME_ACCESSORY_TERMS
        | bot.PROTECTIVE_COVER_TERMS | bot.KNOWN_GAME_TITLE_TERMS
        | bot.EMPTY_PACKAGING_TERMS,
    )
    return {
        "cfg": cfg,
        "blacklist": blacklist,
        "rule_index": rule_index,
        "reference_catalog": bot.ReferenceCatalog.load(bot.PRICECHARTING_CATALOG_PATH),
        "device_catalog": bot.DeviceCatalog.load(bot.DEVICE_CATALOG_PATH),
    }


def would_alert(title, price, ctx):
    """Même enchaînement que scan_search, sans réseau ni état."""
    cfg = ctx["cfg"]
    blocked, *_ = bot.blacklist_check(
        title, "", ctx["blacklist"], check_accessories=False,
    )
    if blocked:
        return False
    _, rule, _ = bot.match_listing(
        title, price, cfg,
        rule_index=ctx["rule_index"],
        reference_catalog=ctx["reference_catalog"],
        device_catalog=ctx["device_catalog"],
    )
    if rule is None:
        return False
    _, _, _, margin, _, roi = bot.score_candidate(rule, price, cfg)
    return (margin is not None
            and margin >= float(cfg.get("candidate_min_margin", 8))
            and roi >= float(cfg.get("candidate_min_roi_pct", 20)))


class FalsePositiveHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.disable(logging.CRITICAL)
        cls.ctx = _build_context()

    @classmethod
    def tearDownClass(cls):
        logging.disable(logging.NOTSET)

    def test_history_false_positives_are_rejected(self):
        rows = [
            json.loads(line)
            for line in HISTORY_PATH.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertGreater(len(rows), 50)
        for row in rows:
            # Les 👍/👎 de l'interface ne bloquent pas : ce test tourne avant
            # chaque scan GitHub, un nouveau 👎 ne doit pas arrêter le bot
            # avant qu'une règle ait été ajoutée pour lui.
            if (row["item_id"] in REAL_DEALS_IN_HISTORY
                    or row.get("origine") == "interface"):
                continue
            title = row["title"].split(" | Vinted")[0].strip()
            with self.subTest(title=title):
                self.assertFalse(would_alert(title, float(row["price"]), self.ctx))

    def test_real_deals_in_history_still_alert(self):
        rows = {
            row["item_id"]: row
            for row in map(json.loads, HISTORY_PATH.read_text(encoding="utf-8").splitlines())
        }
        for item_id in REAL_DEALS_IN_HISTORY:
            row = rows[item_id]
            title = row["title"].split(" | Vinted")[0].strip()
            with self.subTest(title=title):
                self.assertTrue(would_alert(title, float(row["price"]), self.ctx))

    def test_live_false_positives_are_rejected(self):
        for title, price in LIVE_FALSE_POSITIVES:
            with self.subTest(title=title):
                self.assertFalse(would_alert(title, price, self.ctx))

    def test_real_controllers_stay_detected(self):
        for title, price in REAL_CONTROLLERS:
            with self.subTest(title=title):
                self.assertTrue(would_alert(title, price, self.ctx))

    def test_switch_bundle_naming_the_console_stays_detected(self):
        self.assertTrue(would_alert("Lot de 6 jeux Nintendo Switch", 25.0, self.ctx))

    def test_legitimate_listings_stay_detected(self):
        for title, price in MUST_STAY_DETECTED:
            with self.subTest(title=title):
                self.assertTrue(would_alert(title, price, self.ctx))

    def test_packaging_sold_alone_detection(self):
        self.assertTrue(bot._packaging_sold_alone(
            "Zelda Skyward sword édition limitée (boite et notices uniquement)"))
        self.assertTrue(bot._packaging_sold_alone(
            "Lot de 2 boîtes Nintendo Switch – Mario + Rayman"))
        self.assertFalse(bot._packaging_sold_alone(
            "Mario Kart 8 jeu uniquement, pas de boîte"))
        self.assertFalse(bot._packaging_sold_alone(
            "Mario Kart 8 Deluxe complet avec boîte et notice"))


if __name__ == "__main__":
    unittest.main()

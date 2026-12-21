import copy
import unittest

import repair_mode as rm

RULES = dict(rm.DEFAULT_RULES)
MODEL = {
    "nom": "PS5", "actif": True,
    "variantes": ["ps5", "playstation 5"],
    "exclure": ["digital", "manette", "jeu"],
    "revente_prudente": 350,
    "pannes": [
        {"nom": "Lecteur HS", "mots": ["lecteur hs", "lezer kapot"], "piece": 70},
        {"nom": "HDMI", "mots": ["hdmi hs", "geen beeld"], "piece": 25},
        {"nom": "Ventilateur", "mots": ["ventilateur"], "piece": None},
    ],
}


def catalog(**changes):
    model = copy.deepcopy(MODEL)
    model.update(changes)
    return {"regles": dict(RULES), "modeles": [model]}


class CeilingTests(unittest.TestCase):
    def test_example_from_the_brief(self):
        # Revente 350, pièce 70, ~15 € de frais, marge 100 -> environ 165 €.
        rules = dict(RULES, livraison=4.5, protection_fixe=0.7, protection_pct=0.05)
        self.assertIn(rm.max_offer(350, 70, rules), range(160, 170))

    def test_buying_at_the_ceiling_keeps_the_margin(self):
        ceiling = rm.max_offer(350, 70, RULES)
        margin = 350 - ceiling - rm.fees(ceiling, RULES) - 70
        self.assertGreaterEqual(margin, 100)
        self.assertLess(350 - (ceiling + 1) - rm.fees(ceiling + 1, RULES) - 70, 101)

    def test_unknown_inputs_give_no_ceiling(self):
        self.assertIsNone(rm.max_offer(None, 70, RULES))
        self.assertIsNone(rm.max_offer(350, None, RULES))


class EvaluateTests(unittest.TestCase):
    def test_deal_when_everything_is_known_and_cheap(self):
        result = rm.evaluate("PS5 lecteur HS sinon parfait", 120, catalog())
        self.assertEqual(result["statut"], rm.AFFAIRE)
        self.assertEqual(result["pannes"], ["Lecteur HS"])
        self.assertGreaterEqual(result["marge"], 100)
        self.assertEqual(result["plafond"], rm.max_offer(350, 70, RULES))

    def test_dutch_keywords(self):
        self.assertEqual(rm.evaluate("Playstation 5 lezer kapot", 120, catalog())["statut"],
                         rm.AFFAIRE)

    def test_too_expensive_gives_ceiling_to_negotiate(self):
        result = rm.evaluate("PS5 lecteur HS", 250, catalog())
        self.assertEqual(result["statut"], rm.A_NEGOCIER)
        self.assertLess(result["plafond"], 250)

    def test_over_300_is_ignored(self):
        self.assertIsNone(rm.evaluate("PS5 lecteur HS", 310, catalog()))

    def test_unidentified_fault_is_to_check_not_a_deal(self):
        result = rm.evaluate("PS5 en panne ne s'allume pas", 80, catalog())
        self.assertEqual(result["statut"], rm.A_VERIFIER)
        self.assertIn("panne non identifiable dans le titre", result["manque"])

    def test_unknown_part_price_is_to_check(self):
        result = rm.evaluate("PS5 ventilateur bruyant", 80, catalog())
        self.assertEqual(result["statut"], rm.A_VERIFIER)
        self.assertTrue(any("Ventilateur" in m for m in result["manque"]))

    def test_unknown_resale_is_to_check(self):
        result = rm.evaluate("PS5 lecteur HS", 80, catalog(revente_prudente=None))
        self.assertEqual(result["statut"], rm.A_VERIFIER)
        self.assertIn("prix de revente prudent", result["manque"])

    def test_several_faults_are_summed_and_flagged(self):
        result = rm.evaluate("PS5 lecteur HS et hdmi hs", 60, catalog())
        self.assertEqual(result["pieces"], 95)
        self.assertEqual(result["statut"], rm.A_VERIFIER)

    def test_working_console_is_not_a_repair_listing(self):
        self.assertIsNone(rm.evaluate("PS5 comme neuve avec boîte", 250, catalog()))

    def test_excluded_and_other_models_are_ignored(self):
        self.assertIsNone(rm.evaluate("Manette PS5 drift HS", 20, catalog()))
        self.assertIsNone(rm.evaluate("PS5 digital lecteur HS", 100, catalog()))
        self.assertIsNone(rm.evaluate("Switch OLED écran cassé", 50, catalog(), open_discovery=False))
        self.assertEqual(rm.evaluate("Switch OLED écran cassé", 50, catalog())["statut"], rm.A_VERIFIER)

    def test_fault_only_in_description_is_to_check(self):
        self.assertIsNone(rm.evaluate("PS5 avec manette", 150, catalog()))
        result = rm.evaluate("PS5 disc 825 Go", 150, catalog(), fault_search=True)
        self.assertEqual(result["statut"], rm.A_VERIFIER)
        self.assertIn("panne seulement dans la description : la lire", result["manque"])
        self.assertTrue(rm.is_fault_query("ps5 kapot"))
        self.assertFalse(rm.is_fault_query("ps5"))

    def test_component_plus_broken_word_identifies_the_fault(self):
        model = copy.deepcopy(MODEL)
        model["pannes"][1]["composants"] = ["hdmi", "hmdi"]
        cat = {"regles": dict(RULES), "modeles": [model]}
        result = rm.evaluate("Ps5 hmdi hs", 100, cat)          # faute de frappe réelle
        self.assertEqual(result["pannes"], ["HDMI"])
        self.assertIsNone(rm.evaluate("PS5 avec câble hdmi", 250, cat))   # pas de mot de panne

    def test_working_console_with_component_word_is_ignored(self):
        shipped = rm.load_catalog()
        for title in ("PS5 avec câble hdmi", "Switch OLED écran parfait", "PS5 lecteur blu-ray 825 Go",
                      "Switch OLED + joycons", "PS5 ventilateur silencieux"):
            with self.subTest(title=title):
                self.assertIsNone(rm.evaluate(title, 200, shipped))

    def test_real_titles_seen_on_vinted(self):
        shipped = rm.load_catalog()
        for title, fault in (("Ps5 hmdi hs", "Port HDMI"),
                             ("Switch oled écran hs avec compte fortnite", "Écran cassé"),
                             ("PS5 lecteur ne marche plus", "Lecteur de disque HS")):
            with self.subTest(title=title):
                self.assertEqual(rm.evaluate(title, 100, shipped)["pannes"], [fault])

    def test_inactive_model_is_ignored(self):
        self.assertIsNone(rm.evaluate("PS5 lecteur HS", 120, catalog(actif=False)))


class ShippedCatalogTests(unittest.TestCase):
    def test_shipped_catalog_is_valid_and_never_calls_unknown_parts_a_deal(self):
        shipped = rm.load_catalog()
        self.assertGreaterEqual(len(shipped["modeles"]), 5)
        for title in ("PS5 lecteur HS", "Switch OLED écran cassé", "Xbox Series X hdmi kapot"):
            result = rm.evaluate(title, 50, shipped)
            with self.subTest(title=title):
                self.assertIsNotNone(result)
                self.assertNotEqual(result["statut"], rm.AFFAIRE)

    def test_longest_variant_picks_the_right_ps5(self):
        shipped = rm.load_catalog()
        self.assertEqual(rm.evaluate("PS5 digital hdmi hs", 50, shipped)["modele"],
                         "PlayStation 5 Digital")
        self.assertEqual(rm.evaluate("PS5 slim lecteur HS", 50, shipped)["modele"],
                         "PlayStation 5 Slim (lecteur)")


class RepairScannerTests(unittest.TestCase):
    def test_searches_are_targeted_and_deduplicated(self):
        import repair_scanner as rs
        plan = rs.plan_searches(catalog())
        self.assertEqual(plan, ["ps5", "ps5 hs", "ps5 kapot", "ps5 defect"])
        self.assertEqual(rs.plan_searches(catalog(actif=False)), [])

    def test_items_are_sorted_into_statuses_and_noise_is_counted(self):
        import repair_scanner as rs
        now = 2_000_000_000
        items = [
            {"id": 1, "title": "PS5 lecteur HS", "price": {"amount": "120"}, "created_at_ts": now - 600},
            {"id": 2, "title": "PS5 en panne", "price": {"amount": "90"}, "created_at_ts": now - 600},
            {"id": 3, "title": "PS5 comme neuve", "price": {"amount": "280"}, "created_at_ts": now - 600},
            {"id": 4, "title": "PS5 lecteur HS", "price": {"amount": "100"}, "created_at_ts": now - 99 * 3600},
        ]
        seen, stats = {}, {"lues": 0, "deja_vues": 0, "trop_anciennes": 0, "hors_mode": 0}
        found = rs.evaluate_items(items, catalog(), seen, 72, now, stats)
        self.assertEqual([(r["id"], r["statut"]) for r in found],
                         [("1", rm.AFFAIRE), ("2", rm.A_VERIFIER)])
        self.assertEqual((stats["hors_mode"], stats["trop_anciennes"]), (1, 1))
        again = rs.evaluate_items(items, catalog(), seen, 72, now, stats)
        self.assertEqual(again, [])
        self.assertEqual(stats["deja_vues"], 4)


class GeneralScannerCeilingTests(unittest.TestCase):
    def test_general_cards_get_a_ceiling_that_keeps_the_rule_margin(self):
        import vinted_api_light as bot
        cfg = {"shipping_estimate": 4.5, "buyer_protection_estimate": {"fixed": 0.7, "pct": 0.05}}
        rule = {"resale_low": 30, "min_margin": 8}
        ceiling = bot.max_offer_price(rule, cfg)
        total = ceiling + bot.fee_estimate(ceiling, cfg)
        self.assertGreaterEqual(30 - total, 8)
        self.assertIsNone(bot.max_offer_price({}, cfg))


if __name__ == "__main__":
    unittest.main()

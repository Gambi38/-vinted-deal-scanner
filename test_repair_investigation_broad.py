import unittest

from repair_investigation import investigate_repair


class BroadIntakeTests(unittest.TestCase):
    def test_product_categories_no_model_guesses(self):
        for title, description, family, fault in (
            ("Machine à coudre", "L’aiguille ne bouge plus.", "sewing", "movement"),
            ("Batterie électronique", "Ne s’allume plus.", "instrument", "power"),
            ("Gitaar", "Hij werkt niet.", "instrument", "generic_defect"),
            ("Wasdroger", "Verwarmt niet.", "appliance", "heating"),
            ("Elektrische fiets", "Laadt niet meer.", "electric_bike", "charging"),
            ("Robotic lawn mower", "Does not turn on.", "garden_tool", "power"),
            ("Imprimante 3D", "Chariot bloqué.", "printer_3d", "movement"),
            ("Ethernet switch", "Ethernet does not work.", "network", "connection"),
        ):
            with self.subTest(title=title):
                item = investigate_repair(title, description)
                self.assertEqual(item["family"], family)
                self.assertEqual(item["status"], "A_VERIFIER")
                self.assertIsNone(item["identified_model"])
                self.assertIn(fault, {entry["code"] for entry in item["faults"]})

    def test_unknown_needs_whole_item_and_a_real_claim(self):
        item = investigate_repair("ZX Frog", "La machine est vendue entière. Elle ne s'allume plus.")
        self.assertEqual(item["family"], "other")
        self.assertFalse(item["safety_blocked"])
        for desc in ("Appareil complet, non testé", "Appareil complet vendu pour pièces",
                     "Appareil complet non inclus. Ne s’allume plus.",
                     "Sans appareil complet. Ne marche pas."):
            with self.subTest(desc=desc):
                self.assertIsNone(investigate_repair("ZX Frog", desc))

    def test_new_spares_cannot_be_whole_device(self):
        for title, desc in (
            ("Pompe de lave-vaisselle HS", ""),
            ("La buse imprimante 3D est cassée", ""),
            ("Motor elektrische fiets kapot", ""),
            ("Routeur HS", "Uniquement le câble. Appareil non inclus."),
            ("Moteur de tondeuse HS", "Unité complète."),
        ):
            with self.subTest(title=title):
                self.assertIsNone(investigate_repair(title, desc))

    def test_safety_never_eligible_for_valuation(self):
        r = investigate_repair("Plaque induction", "Elle donne des décharges.")
        self.assertTrue(r["safety_blocked"])
        self.assertEqual(r["status"], "A_VERIFIER")
        self.assertIn("safety_hazard", {x["code"] for x in r["risks"]})
        self.assertTrue(any("Ne pas alimenter ni tester" in x for x in r["checks"]))
        self.assertFalse({"prix", "marge", "plafond"} & r.keys())
        r = investigate_repair("Vélo électrique batterie gonflée")
        self.assertTrue(r["safety_blocked"])
        r = investigate_repair("Machine à laver", "Sans fuite de gaz. Ne chauffe plus.")
        self.assertFalse(r["safety_blocked"])

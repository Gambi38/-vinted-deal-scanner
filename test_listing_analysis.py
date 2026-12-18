import unittest

import listing_analysis as la


class FunctioningTests(unittest.TestCase):
    def test_three_different_states(self):
        self.assertEqual(la.functioning("Switch OLED testée, fonctionne parfaitement")[0], la.TESTE_OK)
        self.assertEqual(la.functioning("Switch OLED non testée")[0], la.NON_TESTE)
        self.assertEqual(la.functioning("Switch OLED ne s'allume pas")[0], la.HS)
        self.assertEqual(la.functioning("Switch OLED bleue")[0], la.INCONNU)

    def test_negation_is_not_working(self):
        self.assertEqual(la.functioning("PS5 non fonctionnelle")[0], la.HS)
        self.assertEqual(la.functioning("PS5 pas testée")[0], la.NON_TESTE)

    def test_dutch(self):
        self.assertEqual(la.functioning("PS5 werkt perfect")[0], la.TESTE_OK)
        self.assertEqual(la.functioning("PS5 niet getest")[0], la.NON_TESTE)
        self.assertEqual(la.functioning("PS5 kapot")[0], la.HS)

    def test_evidence_is_kept(self):
        state, evidence, _ = la.functioning("Switch OLED", "Console testée, fonctionne très bien, vendue car double")
        self.assertEqual(state, la.TESTE_OK)
        self.assertEqual(evidence[0]["source"], "description")
        self.assertIn("fonctionne", evidence[0]["extrait"])

    def test_contradiction_is_a_doubt_not_a_guess(self):
        state, evidence, doubts = la.functioning("PS5 fonctionne parfaitement", "Le lecteur ne fonctionne pas")
        self.assertEqual(state, la.INCONNU)
        self.assertEqual(len(doubts), 1)
        self.assertEqual(len(evidence), 2)


class TypeTests(unittest.TestCase):
    def test_comparable_groups_are_separated(self):
        groups = {
            "Nintendo Switch OLED complète avec dock et joycons": la.COMPLET,
            "Switch OLED console seule": la.CONSOLE_SEULE,
            "Dock Nintendo Switch OLED": la.ACCESSOIRE,
            "Boîte vide Switch OLED": la.BOITE_VIDE,
            "Lot de 2 Switch OLED": la.LOT,
            "Switch OLED HS pour pièces": la.POUR_PIECES,
        }
        for title, kind in groups.items():
            with self.subTest(title=title):
                state, _, _ = la.functioning(title)
                qty, _ = la.quantity(title)
                self.assertEqual(la.listing_type(title, "", state, qty)[0], kind)
        keys = {la.comparable_group(t, "Switch OLED") for t in groups}
        self.assertEqual(len(keys), len(groups))

    def test_empty_box_found_in_description(self):
        kind, evidence = la.listing_type("PS5 édition God of War", "Attention : boîte vide, pas de console")
        self.assertEqual(kind, la.BOITE_VIDE)
        self.assertEqual(evidence["source"], "description")


class AnalyseTests(unittest.TestCase):
    def test_full_analysis_with_evidence(self):
        result = la.analyse(
            "Switch OLED + 2 jeux", "Testée, fonctionne parfaitement. Avec dock, chargeur et boîte d'origine.",
            vinted_condition="Très bon état", nb_photos=6, product="Nintendo Switch OLED")
        self.assertEqual(result["fonctionnement"]["valeur"], la.TESTE_OK)
        self.assertEqual(result["type"]["valeur"], la.COMPLET)
        names = {a["valeur"] for a in result["accessoires"]}
        self.assertTrue({"jeux", "dock", "chargeur", "boîte"} <= names)
        self.assertEqual(result["doutes"], [])
        self.assertGreaterEqual(result["solidite"], 0.9)

    def test_vinted_condition_contradicting_text_is_a_doubt(self):
        result = la.analyse("PS5 ne s'allume plus", vinted_condition="Neuf sans étiquette")
        self.assertTrue(result["doutes"])
        self.assertLess(result["solidite"], 0.3)

    def test_photo_contradiction(self):
        result = la.analyse("PS5 comme neuve, testée fonctionne", photo_condition="damaged")
        self.assertTrue(any("photos" in d for d in result["doutes"]))

    def test_untested_weakens_evidence(self):
        ok = la.analyse("PS5 testée fonctionne", product="PS5")["solidite"]
        untested = la.analyse("PS5 non testée", product="PS5")["solidite"]
        self.assertLess(untested, ok)

    def test_excluded_accessory_is_not_included(self):
        names = {a["valeur"] for a in la.accessories("Switch OLED sans dock avec manette")}
        self.assertIn("manette", names)
        self.assertNotIn("dock", names)


class RankingTests(unittest.TestCase):
    def test_value_prefers_margin_evidence_and_speed(self):
        fast_solid = la.opportunity_value(60, 0.9, la.estimated_resale_days(demand_score=5))
        slow_solid = la.opportunity_value(60, 0.9, la.estimated_resale_days(demand_score=3))
        fast_weak = la.opportunity_value(60, 0.3, la.estimated_resale_days(demand_score=5))
        self.assertGreater(fast_solid, slow_solid)
        self.assertGreater(fast_solid, fast_weak)

    def test_confirmed_sales_drive_the_delay(self):
        self.assertEqual(la.estimated_resale_days({"sold": 4, "median_minutes": 2880}, 3), 2.0)
        self.assertEqual(la.estimated_resale_days({"sold": 1, "median_minutes": 20}, 4), 7.0)


if __name__ == "__main__":
    unittest.main()

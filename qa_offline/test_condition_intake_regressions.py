import unittest

import repair_intake as intake
import repair_mode as rm


class ConditionIntakeRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = rm.load_catalog()

    def classify(self, title, description, mode="repair"):
        url = "https://www.2ememain.be/v/electronique/test/m123456789-test"
        result = intake.batch_candidate(
            [{"title": title, "description": description, "price": 25, "url": url}],
            self.catalog, mode=mode,
        )
        return result

    def repair_only(self, title, description):
        repair = self.classify(title, description)["accepted"][0]["candidate"]
        self.assertEqual(repair["statut"], rm.A_VERIFIER)
        self.assertIsNone(repair["marge"])
        self.assertIsNone(repair["plafond"])
        resale = self.classify(title, description, "resale")
        self.assertFalse(resale["accepted"])
        self.assertIn("panne", resale["errors"][0]["error"])
        return repair["enquete"]

    def test_ipad_on_with_cracked_screen_and_packaging_included(self):
        evidence = self.repair_only(
            "iPad 9e génération",
            "Fonctionne parfaitement. Vitre fissurée. Boîte vide d'origine incluse.",
        )
        self.assertEqual([x["code"] for x in evidence["faults"]], ["display_physical"])

    def test_box_only_claim_is_not_a_complete_device(self):
        for title, description in (
            ("Boîte vide pour iPad 9e génération", "Boîte d'origine incluse, écran fissuré du modèle associé."),
            ("iPad 9e génération", "Uniquement boîte vide d'origine incluse. Écran fissuré du modèle associé."),
        ):
            with self.subTest(title=title, description=description):
                self.assertFalse(self.classify(title, description)["accepted"])
                self.assertFalse(self.classify(title, description, "resale")["accepted"])

    def test_ds_lite_hinge_and_accessories_are_not_functional_resale(self):
        evidence = self.repair_only(
            "Nintendo DS Lite",
            "Fonctionne parfaitement. Charnière cassée. Chargeur et stylet manquants.",
        )
        self.assertEqual([x["code"] for x in evidence["faults"]], ["hinge"])
        self.assertIn("missing_accessory", {x["code"] for x in evidence["risks"]})

    def test_ps4_claim_contradicted_by_intermittent_shutdown(self):
        for title, shutdown in (
            ("Sony PS4", "Parfois elle s’éteint toute seule."),
            ("Sony PS4 Slim", "S’éteint de temps en temps."),
        ):
            with self.subTest(title=title):
                evidence = self.repair_only(title, "Fonctionne parfaitement. " + shutdown)
                self.assertEqual([x["code"] for x in evidence["faults"]], ["intermittent_failure"])
                self.assertIn("contradiction", {x["code"] for x in evidence["risks"]})

    def test_no_service_or_accessory_widening(self):
        for title, description in (
            ("Chargeur iPad A2602", "Fonctionne parfaitement. Boîte vide d'origine incluse."),
            ("Service de réparation iPad A2602", "Fonctionne parfaitement."),
            ("Projecteur Epson EH-TW650", "Fonctionne. Chargeur uniquement."),
        ):
            with self.subTest(title=title):
                self.assertFalse(self.classify(title, description, "resale")["accepted"])

        for title in ("Service de réparation Nintendo DS Lite", "Charnière cassée pour Nintendo DS Lite"):
            self.assertFalse(self.classify(title, "Charnière cassée.")["accepted"])


    def test_wanted_and_service_only_are_not_listings_in_either_batch_mode(self):
        for title in (
            "Je rachète votre PS5 Slim en panne",
            "Gezocht PS5 Slim defect",
            "Service de dépannage PS5 Slim en panne",
            "Service de transport MacBook Air M1 écran cassé",
        ):
            with self.subTest(title=title):
                for mode in ("repair", "resale"):
                    response = self.classify(title, "Fonctionne parfaitement.", mode)
                    self.assertFalse(response["accepted"])
                    self.assertIn("recherches", response["errors"][0]["error"])

    def test_delivery_or_transport_mention_does_not_make_it_a_service(self):
        self.assertTrue(self.classify(
            "Projecteur Epson EH-TW650", "Fonctionne parfaitement. Service de transport possible.", "resale"
        )["accepted"])
        self.assertTrue(self.classify(
            "iPad 9e génération", "Écran fissuré. Livraison et remorquage possibles."
        )["accepted"])
        self.assertFalse(self.classify(
            "Projecteur Epson EH-TW650", "Ne s'allume plus. Transport uniquement. Appareil non vendu."
        )["accepted"])

if __name__ == "__main__":
    unittest.main()

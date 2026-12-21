import unittest

from repair_investigation import investigate_repair


class RepairInvestigationTests(unittest.TestCase):
    def codes(self, result, field="faults"):
        return {entry["code"] for entry in result[field]}

    def test_exact_fault_and_evidence_in_source_language(self):
        result = investigate_repair("Dell Latitude 5420", "Scherm gebarsten, laptop werkt perfect.")
        self.assertEqual(result["family"], "pc")
        self.assertIsNone(result["identified_model"])
        self.assertEqual(result["status"], "A_VERIFIER")
        self.assertEqual(result["faults"], [{
            "code": "display_physical", "label": "Écran physiquement endommagé",
            "source": "description", "excerpt": "Scherm gebarsten, laptop werkt perfect"
        }])
        self.assertEqual(result["risks"], [])
        self.assertIn("image externe", result["checks"][1])
        self.assertFalse({"prix", "marge", "plafond"} & result.keys())

    def test_not_tested_or_search_word_is_not_explicit_fault(self):
        for title, description in (
                ("Nintendo Switch non testée", ""),
                ("Laptop à débattre", "Pas de batterie gonflée, non testé."),
                ("Console NSW", "Aucun écran fissuré; normale."),
                ("Steam Deck no power issue", "Works perfectly."),
                ("Lot PC portables non testés", "Vendu en l'état.")):
            with self.subTest(title=title):
                self.assertIsNone(investigate_repair(title, description))

    def test_whole_for_parts_is_manual_review_not_automatic_rejection(self):
        result = investigate_repair("Nintendo Switch V2 pour pièces", "Ne s'allume plus.")
        self.assertEqual(self.codes(result), {"power", "for_parts"})
        self.assertEqual(self.codes(result, "risks"), {"power", "for_parts"})
        self.assertIn("diagnostic", " ".join(result["checks"]))

    def test_true_accessory_only_and_separate_spare_part_excluded(self):
        examples = (
            ("Batterie de remplacement PS5 HS", ""),
            ("Dock Nintendo Switch kapot", ""),
            ("Nintendo Switch OLED manette uniquement HS", ""),
            ("Lot de 2 écrans pour Nintendo Switch cassés", "Pour pièces."),
            ("Keyboard for laptop broken", ""),
            ("Nintendo Switch pour pièces", "Uniquement le dock; console non incluse."),
            ("Nintendo Switch HS", "Uniquement le dock. Avec câble."),
        )
        for title, description in examples:
            with self.subTest(title=title):
                self.assertIsNone(investigate_repair(title, description))

    def test_first_party_other_item_needs_evidence(self):
        result = investigate_repair("Marque inconnue, appareil complet", "Scherm gebarsten, niet getest.")
        self.assertEqual(result["family"], "other")
        self.assertEqual(self.codes(result, "risks"), {"untested"})
        self.assertIsNone(investigate_repair("Fabricant inconnu noire", "Scherm gebarsten"))

    def test_several_faults_and_danger_get_no_generic_claim(self):
        result = investigate_repair("MacBook Air écran fissuré", "Tombé dans l'eau. Batterie gonflée.")
        self.assertEqual(self.codes(result), {"display_physical", "water", "battery_swollen"})
        self.assertEqual(self.codes(result, "risks"), {"water", "battery_swollen"})
        self.assertTrue(any("Ne pas charger" in check for check in result["checks"]))

    def test_proof_keeps_late_fault_visible(self):
        description = "Détails fournis par le vendeur " * 25 + "écran fissuré"
        result = investigate_repair("MacBook Air", description)
        self.assertIn("écran fissuré", result["faults"][0]["excerpt"])

    def test_evidence_from_english_and_dutch_is_supported(self):
        cases = [
            ("GoPro HERO13 Black", "Won't charge", "photo", "charging"),
            ("Shure MV6", "does not work", "audio", "generic_defect"),
            ("MacBook Air", "zonder ssd", "mac", "missing_storage"),
            ("Nintendo Wii U", "leest geen schijven", "console", "reader"),
            ("Laptop", "toetsen ontbreken", "pc", "physical_keys"),
            ("Visseuse Festool", "Mandrin bloqué", "other", "chuck"),
            ("Machine à café DeLonghi ne chauffe plus", "", "other", "heating"),
            ("Projecteur Epson ne s'allume plus", "", "other", "power"),
            ("Miele stofzuiger gaat niet aan", "", "other", "power"),
            ("Denon no sound", "", "audio", "audio_output"),
            ("Krups coffee machine", "La pompe ne démarre plus", "other", "pump"),
        ]
        for title, description, family, fault in cases:
            with self.subTest(title=title):
                result = investigate_repair(title, description)
                self.assertEqual(result["family"], family)
                self.assertIn(fault, self.codes(result))


if __name__ == "__main__":
    unittest.main()

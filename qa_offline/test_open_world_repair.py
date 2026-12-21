import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import dashboard
import repair_scanner as rs
from qa_offline.test_repair_pipeline import FakeReader

import repair_mode as rm


class OpenWorldRepairTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = rm.load_catalog()

    def evaluate(self, title, price=65, description="", **options):
        return rm.evaluate(title, price, self.catalog, extra_text=description, **options)

    def test_explicit_faults_on_uncatalogued_durable_products(self):
        for title in (
            "Visseuse Festool T18+ mandrin bloqué",
            "Machine à café DeLonghi EC685 ne chauffe plus",
            "Projecteur Epson EH-TW650 ne s'allume plus",
            "Miele C3 stofzuiger gaat niet aan",
            "Denon AVR-X1800H no sound",
        ):
            with self.subTest(title=title):
                review = self.evaluate(title)
                self.assertIsNotNone(review)
                self.assertEqual(review["statut"], rm.A_VERIFIER)
                self.assertTrue(review["manque"])
                for key in ("marge", "plafond", "revente", "pieces"):
                    self.assertIsNone(review[key], key)

    def test_unknown_title_description_can_supply_actual_fault(self):
        review = self.evaluate("Machine à café Krups EA8108", description="La pompe ne démarre plus.")
        self.assertIsNotNone(review)
        self.assertEqual(review["statut"], rm.A_VERIFIER)
        self.assertIsNone(review["marge"])

    def test_noise_and_price_cap(self):
        for title, price in (
            ("Veste vintage pas testée", 30),
            ("Machine à café Krups EA8108 fonctionne parfaitement", 50),
            ("Batterie de remplacement pour visseuse Festool T18+ HS", 20),
            ("Coque seule pour projecteur Epson EH-TW650 cassée", 8),
            ("Visseuse Festool T18+ mandrin bloqué", 301),
        ):
            with self.subTest(title=title):
                self.assertIsNone(self.evaluate(title, price, fault_search=True))

    def test_fault_mentioned_only_in_past_is_not_treated_as_current(self):
        for title, description in (
            ("Projecteur Epson EH-TW650", "Ne s'allumait plus. Réparé, fonctionne parfaitement."),
            ("Machine à café Krups EA8108 fonctionne parfaitement", "Pas de fuite, chauffe normalement."),
        ):
            with self.subTest(title=title):
                self.assertIsNone(self.evaluate(title, description=description))

    def test_vague_fault_is_never_an_actionable_deal(self):
        for title in (
            "Visseuse Festool T18+ à vérifier",
            "Projecteur Epson EH-TW650 non testé",
            "Machine à café Krups EA8108 à réparer",
        ):
            with self.subTest(title=title):
                review = self.evaluate(title, fault_search=True)
                if review is not None:
                    self.assertEqual(review["statut"], rm.A_VERIFIER)
                    self.assertIsNone(review["marge"])
                    self.assertIsNone(review["plafond"])

    def test_heavy_faults_never_claim_margin_or_ceiling(self):
        for title in (
            "Projecteur Epson EH-TW650 ne s'allume plus, carte mère HS",
            "Machine à café Krups EA8108 ne démarre plus après un dégât des eaux",
        ):
            with self.subTest(title=title):
                review = self.evaluate(title)
                if review is not None:
                    self.assertEqual(review["statut"], rm.A_VERIFIER)
                    self.assertIsNone(review["marge"])
                    self.assertIsNone(review["plafond"])

    def test_narrow_mode_keeps_unknowns_out(self):
        self.assertIsNone(
            self.evaluate("Projecteur Epson EH-TW650 ne s'allume plus", open_discovery=False)
        )


class OpenWorldRepairPipelineTest(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_durable_fault_is_persisted_separately_from_noise(self):
        query = "ne s'allume plus"
        now = time.time()
        rows = [
            {"id": "9001", "title": "Projecteur Epson EH-TW650 ne s'allume plus", "price": 65, "created_at_ts": now},
            {"id": "9002", "title": "Veste vintage pas testée", "price": 25, "created_at_ts": now},
        ]
        reader = FakeReader({query: rows})
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            with (
                patch.object(rs, "RESULTS_PATH", data_dir / "reparations.jsonl"),
                patch.object(dashboard, "DATA_DIR", data_dir),
                patch("watch_finder.send_ntfy") as notify,
            ):
                stats = await rs.run_cycle(reader, None, rm.load_catalog(), {}, 72, targets=[(query, ())])
                cards = dashboard.read_repairs()
        self.assertEqual(stats["lues"], 2)
        self.assertEqual([card["id"] for card in cards], ["9001"])
        self.assertEqual(cards[0]["source"], "repair")
        self.assertEqual(cards[0]["repair_status"], rm.A_VERIFIER)
        self.assertIsNone(cards[0]["margin"])
        self.assertIsNone(cards[0]["max_offer"])
        notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()

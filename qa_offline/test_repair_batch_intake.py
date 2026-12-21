import copy
import json
import tempfile
import sqlite3
import unittest

import repair_intake as intake
import repair_mode as rm


UNKNOWN = "Projecteur Epson EH-TW650 ne s'allume plus"
FB = "https://www.facebook.com/marketplace/item/9876543210/"
FB_MOBILE = "https://m.facebook.com/marketplace/item/9876543210?ref=share#marketplace"


class RepairBatchIntakeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = rm.load_catalog()

    def row(self, url=FB, title=UNKNOWN, price=95, **extra):
        return {"title": title, "price": price, "url": url, **extra}

    def test_facebook_direct_public_item_shape_only(self):
        for url in (
            "https://facebook.com/marketplace/",
            "https://www.facebook.com/share/17dEb/",
            "https://www.facebook.com/l.php?u=9876543210",
            "https://fb.me/9876543210",
            "https://www.facebook.com/marketplace/item/1/people",
            "https://www.facebook.com/marketplace/item/not-numeric/",
            "https://www.facebook.com/marketplace/item/1%2F",
            "https://www.facebook.com:443/marketplace/item/123/",
            "https://www.facebook.com@evil.example/marketplace/item/123/",
            "http://www.facebook.com/marketplace/item/123/",
        ):
            with self.subTest(url=url):
                self.assertRaises(ValueError, intake.candidate, self.row(url), self.catalog)

    def test_mobile_and_desktop_deduplicate_on_canonical_facebook_id(self):
        result = intake.batch_candidate({"items": [self.row(FB_MOBILE), self.row(FB)]}, self.catalog)
        self.assertEqual(result["received"], 2)
        self.assertEqual([x["index"] for x in result["accepted"]], [0])
        self.assertEqual(result["accepted"][0]["candidate"]["url"], FB)
        self.assertEqual([x["index"] for x in result["errors"]], [1])
        self.assertIn("déjà présente", result["errors"][0]["error"])

    def test_legacy_sources_keep_canonical_id_and_bare_manual_still_allowed(self):
        rows = [self.row("https://www.vinted.be/items/9876543210-produit?ref=share"),
                self.row("https://www.2dehands.be/v/audio-tv-foto/m9876543210-beamer#fragment"),
                self.row("https://www.ebay.be/itm/proj/9876543210?epid=1"),
                self.row()]
        result = intake.batch_candidate(rows, self.catalog)
        self.assertEqual(len(result["accepted"]), 4)
        self.assertFalse(result["errors"])
        self.assertEqual(len({entry["candidate"]["id"] for entry in result["accepted"]}), 4)
        self.assertEqual(intake.candidate(self.row(""), self.catalog)["url"], "")

    def test_repair_signal_required_and_price_cap_never_rises_above_300(self):
        catalog = copy.deepcopy(self.catalog)
        catalog["regles"]["achat_max"] = 1000
        data = [self.row(title="Veste vintage pas testée"),
                self.row(title="Projecteur Epson EH-TW650 fonctionne parfaitement"),
                self.row(title="Coque seule pour projecteur Epson EH-TW650 cassée"),
                self.row(price="300.01"),
                self.row(price=300)]
        result = intake.batch_candidate(data, catalog)
        self.assertEqual([x["index"] for x in result["accepted"]], [4])
        self.assertEqual([x["index"] for x in result["errors"]], [0, 1, 2, 3])
        self.assertIsNone(result["accepted"][0]["candidate"]["marge"])

    def test_minimum_offer_preserved_without_turning_into_deal(self):
        rows = [self.row(price=95, price_type="minimum"),
                self.row(url=FB.replace("9876543210", "999"), price="Offre minimale : 90,50 €"),
                self.row(url=FB.replace("9876543210", "777"), description="Offre minimale de 90 euros.")]
        result = intake.batch_candidate(rows, self.catalog)
        self.assertFalse(result["errors"])
        for entry in result["accepted"]:
            row = entry["candidate"]
            self.assertEqual(row["price_type"], "minimum")
            self.assertEqual(row["statut"], rm.A_VERIFIER)
            self.assertIsNone(row["plafond"])
        self.assertEqual(result["accepted"][1]["candidate"]["prix"], 90.50)

    def test_mixed_malformed_rows_get_indexed_errors_only(self):
        rows = [None, self.row(""), self.row(price="NaN"), self.row(title=["Projecteur cassé"]), self.row()]
        result = intake.batch_candidate(rows, self.catalog)
        self.assertEqual([x["index"] for x in result["accepted"]], [4])
        self.assertEqual([x["index"] for x in result["errors"]], [0, 1, 2, 3])

    def test_store_batch_leaves_saved_evidence_untouched(self):
        with tempfile.TemporaryDirectory() as data_dir:
            original = intake.candidate(self.row(description="Description originale."), self.catalog)
            duplicate = original | {"description": "Ne pas remplacer."}
            new = intake.candidate(self.row(FB.replace("9876543210", "999")), self.catalog)
            intake.store(data_dir, original)
            self.assertEqual(intake.store_many(data_dir, [duplicate, new, new]), 1)
            rows = {r["id"]: r for r in map(json.loads, intake.saved(data_dir))}
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[original["id"]]["description"], "Description originale.")
            self.assertEqual(intake.store_many(data_dir, [duplicate, new]), 0)

    def test_store_batch_invalid_row_does_not_partially_write(self):
        with tempfile.TemporaryDirectory() as data_dir:
            good = intake.candidate(self.row(), self.catalog)
            broken = good | {"id": None, "time": None}
            with self.assertRaises(sqlite3.IntegrityError):
                intake.store_many(data_dir, [good, broken])
            self.assertEqual(intake.saved(data_dir), [])

    def test_resale_mode_accepts_working_seller_claim_without_valuation(self):
        rows = [self.row("https://www.2ememain.be/v/informatique-logiciels/pc-portables/m9876-thinkpad",
                         "Lenovo ThinkPad T480", description="Fonctionne parfaitement."),
                self.row(FB, "Projecteur Epson EH-TW650", description="Getest en werkend.")]
        result = intake.batch_candidate({"mode": "resale", "items": rows}, self.catalog)
        self.assertFalse(result["errors"])
        for entry in result["accepted"]:
            row = entry["candidate"]
            self.assertEqual((row["intent"], row["statut"]), ("resale", rm.A_VERIFIER))
            self.assertTrue(all(row[key] is None for key in ("revente", "marge", "plafond")))
        self.assertFalse(intake.batch_candidate(rows, self.catalog)["accepted"])

    def test_resale_mode_rejects_faults_accessories_uncertainty_and_non_devices(self):
        data = [
            ("Lenovo ThinkPad T480 HS", "Fonctionne parfaitement."),
            ("Lenovo ThinkPad T480", "Works fine, except: black screen."),
            ("Lenovo ThinkPad T480", "Pas fonctionnel."),
            ("Lenovo ThinkPad T480", "Bel état."),
            ("Boîte seule Lenovo ThinkPad T480", "Fonctionne parfaitement."),
            ("Chargeur pour Lenovo ThinkPad T480", "Fonctionne parfaitement."),
            ("Lot de 2 Lenovo ThinkPad T480", "Fonctionne parfaitement."),
            ("Service de réparation Lenovo ThinkPad T480", "Fonctionne parfaitement."),
            ("Lenovo ThinkPad T480", "Chargeur uniquement, fonctionne parfaitement."),
            ("Article général", "Fonctionne parfaitement."),
            ("Projecteur Full HD 1080p", "Fonctionne parfaitement."),
        ]
        rows = [self.row(title=title, description=desc) for title, desc in data]
        result = intake.batch_candidate(rows, self.catalog, mode="resale")
        self.assertFalse(result["accepted"])
        self.assertEqual([x["index"] for x in result["errors"]], list(range(len(rows))))

    def test_resale_mode_requires_direct_link_and_budget(self):
        title = "Lenovo ThinkPad T480 fonctionne parfaitement"
        rows = [self.row("", title), self.row(FB, title, "300.01"), self.row(FB, title, 300)]
        result = intake.batch_candidate(rows, self.catalog, mode="resale")
        self.assertEqual([x["index"] for x in result["accepted"]], [2])
        self.assertEqual([x["index"] for x in result["errors"]], [0, 1])

    def test_batch_cap_enforced(self):
        for invalid in (None, {}, {"items": "test"}, [], [self.row()] * 31):
            with self.subTest(invalid=invalid):
                self.assertRaises(ValueError, intake.batch_candidate, invalid, self.catalog)


if __name__ == "__main__":
    unittest.main()

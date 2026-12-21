import tempfile
import unittest
from pathlib import Path

from sold_comparables import DATABASE_NAME, add_observation, estimate_resale


NOW = "2026-12-18T07:00:00+00:00"
KEY = {
    "model": "Nintendo Switch", "platform": "Switch", "capacity": "32 Go",
    "condition": "Bon état", "bundle": "Console et chargeur",
}


class SoldComparableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "data"

    def record(self, price=180, reference="v-001", **override):
        row = dict(KEY, source="Reçu utilisateur", reference=reference, price_eur=price,
                   marketplace="vinted", country="BE", sold_at="2026-12-05", currency="EUR",
                   confirmed_sold=True)
        row.update(override)
        return add_observation(self.directory, row, now=NOW)

    def estimate(self, *, key=KEY, marketplace="vinted", country="BE", **options):
        return estimate_resale(self.directory, key, marketplace, country, now=NOW, **options)

    def test_no_database_created_or_price_without_observations(self):
        estimates = self.estimate()
        self.assertFalse(self.directory.exists())
        self.assertEqual(estimates["sample_count"], 0)
        self.assertIsNone(estimates["conservative_resale_eur"])
        self.assertIsNone(estimates["max_purchase_eur"])

    def test_thin_sample_stays_unpriced(self):
        for i in range(4):
            self.record(reference=f"v-{i}")
        row = self.estimate()
        self.assertEqual(row["sample_count"], 4)
        self.assertEqual(row["status"], "insufficient_data")
        self.assertIsNone(row["conservative_resale_eur"])
        self.assertIsNone(row["max_purchase_eur"])

    def test_conservative_lower_quartile_and_costs_are_exact(self):
        for i, value in enumerate(("160,20", 170.25, 180, 191, 260)):
            self.record(value, reference=f"v-{i}", capacity="32gb")
        row = self.estimate(costs_eur=20.15, desired_margin_eur=100)
        self.assertEqual(row["sample_count"], 5)
        self.assertEqual(row["conservative_resale_eur"], 170.25)
        self.assertEqual(row["max_purchase_eur"], 50.1)
        self.assertEqual(row["quantile"], .25)
        self.assertEqual(self.estimate(costs_eur=100, desired_margin_eur=100)["max_purchase_eur"], 0)

    def test_match_all_identity_dimensions_market_and_country_exactly(self):
        self.record()
        for change in (
                {"model": "Nintendo Switch OLED"}, {"platform": "Wii U"}, {"capacity": "64 Go"},
                {"condition": "À réparer"}, {"bundle": "Console seule"}):
            with self.subTest(change=change):
                self.assertEqual(self.estimate(key={**KEY, **change})["sample_count"], 0)
        self.assertEqual(self.estimate(marketplace="eBay")["sample_count"], 0)
        self.assertEqual(self.estimate(country="FR")["sample_count"], 0)
        self.assertEqual(self.estimate(country="be")["sample_count"], 1)

    def test_duplicate_reference_not_recounted_or_overwritten(self):
        url = "https://www.vinted.be/items/12345-switch?utm_source=newsletter"
        self.assertTrue(self.record(180, reference=url)["added"])
        self.assertFalse(self.record(180, reference="http://vinted.be/items/12345?gclid=123",
                                     source="Autre note")["added"])
        result = self.record(200, reference="https://vinted.be/items/12345")
        self.assertTrue(result["conflict"])
        self.assertEqual(result["observation"]["price_eur"], 180)
        self.assertEqual(self.estimate()["sample_count"], 1)
        # Another country/market isn't silently included; explicit selection is required.
        self.assertTrue(self.record(180, reference=url, country="FR")["added"])
        self.assertEqual(self.estimate()["sample_count"], 1)
        self.assertEqual(self.estimate(country="FR")["sample_count"], 1)

    def test_old_records_excluded_without_deleting_them(self):
        self.record(reference="v-old", sold_at="2026-08-01")
        self.record(reference="v-new", sold_at="2026-12-03T18:00:00+01:00")
        self.assertEqual(self.estimate()["sample_count"], 1)
        self.assertEqual(self.estimate(window_days=180)["sample_count"], 2)

    def test_validation_before_creating_database(self):
        invalid = (
            {"confirmed_sold": False}, {"confirmed_sold": "true"}, {"currency": "USD"},
            {"sold_at": "2027-01-01"}, {"sold_at": "2026-12-01T10:00:00"},
            {"bundle": ""}, {"condition": "inconnu"}, {"price_eur": "nan"},
            {"price_eur": 0.001}, {"price_eur": 0}, {"country": "Belgium"},
            {"source": ""}, {"reference": "http://"},
        )
        for bad in invalid:
            row = {**KEY, "source": "Reçu utilisateur", "reference": "v-001", "price_eur": 180,
                   "marketplace": "vinted", "country": "BE", "sold_at": "2026-12-05",
                   "currency": "EUR", "confirmed_sold": True, **bad}
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                add_observation(self.directory, row, now=NOW)
        self.assertFalse((self.directory / DATABASE_NAME).exists())

    def test_threshold_cannot_be_lowered_below_five(self):
        with self.assertRaises(ValueError):
            self.estimate(min_samples=1)


if __name__ == "__main__":
    unittest.main()

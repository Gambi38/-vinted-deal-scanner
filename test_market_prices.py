import unittest

from market_prices import MarketReference

NOW = 2_000_000_000


def items(product, prices, age=0):
    return {f"{product}{n}": {"product": product, "price": p, "last": NOW - age}
            for n, p in enumerate(prices)}


class MarketReferenceTests(unittest.TestCase):
    def test_overvalued_catalogue_is_brought_down_to_the_market(self):
        # Mesuré le 21/12/2026 : Switch 2 vers 250 € sur Vinted, 400 € au catalogue.
        market = MarketReference(items("Switch 2", [240, 250, 250, 252, 255, 260, 245, 250, 249]), now=NOW)
        rule, ref = market.adjust_rule({"label": "Switch 2", "resale_low": 400, "resale_high": 450})
        self.assertEqual(ref["mediane"], 250)
        self.assertEqual(rule["resale_low"], 225)
        self.assertGreater(rule["resale_high"], rule["resale_low"])
        self.assertIn("marché Vinted", rule["external_source"])

    def test_undervalued_catalogue_is_raised_to_the_market(self):
        market = MarketReference(items("OLED", [190, 200, 210, 200, 205, 195, 220, 200]), now=NOW)
        rule, _ = market.adjust_rule({"label": "OLED", "resale_low": 155})
        self.assertEqual(rule["resale_low"], 180)

    def test_too_few_prices_keep_the_catalogue(self):
        market = MarketReference(items("Rare", [100, 110, 120]), now=NOW)
        rule, ref = market.adjust_rule({"label": "Rare", "resale_low": 90})
        self.assertIsNone(ref)
        self.assertEqual(rule["resale_low"], 90)

    def test_mislabelled_accessories_and_lots_are_ignored(self):
        # Bracelets à 6 € et lots à 900 € étiquetés « montre » : écartés.
        prices = [6, 6, 7, 900, 120, 130, 125, 118, 122, 128, 135, 119]
        market = MarketReference(items("Montre", prices), now=NOW)
        ref = market.reference("Montre", catalog_resale=180)
        self.assertEqual(ref["annonces"], 8)
        self.assertAlmostEqual(ref["mediane"], 123.5)

    def test_old_prices_are_forgotten(self):
        market = MarketReference(items("X", [100] * 10, age=30 * 86400), now=NOW)
        self.assertIsNone(market.reference("X"))

    def test_original_rule_is_never_modified(self):
        market = MarketReference(items("Y", [50] * 10), now=NOW)
        original = {"label": "Y", "resale_low": 80}
        market.adjust_rule(original)
        self.assertEqual(original["resale_low"], 80)


if __name__ == "__main__":
    unittest.main()

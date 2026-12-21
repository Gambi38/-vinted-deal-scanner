import unittest

from repair_economics import evaluate_economics

MODEL = "Sony A7 IV ILCE-7M4 Body"
PART = {"exact_model": MODEL, "exact_compatibility": True, "deliverable": True,
        "delivered_cost": 50, "evidence": "part-shop/ilce-7m4-quote"}
SALES = tuple({"exact_model": MODEL, "verified": True, "status": "sold", "price": price,
               "days_to_sell": days, "evidence": f"sales/{index}"}
              for index, (price, days) in enumerate(((440, 8), (470, 2), (575, 7), (600, 15), (655, 3))))


class RepairEconomicsTest(unittest.TestCase):
    def evaluate(self, **overrides):
        args = dict(exact_model=MODEL, asking_price=200, parts=(PART,), verified_sales=SALES,
                    inbound_shipping=8, buyer_protection=10, resale_fees=5, labor=20, reserves=7)
        return evaluate_economics(**(args | overrides))

    def test_exact_sale_cohort_gives_conservative_estimate(self):
        item = self.evaluate()
        self.assertEqual(item["status"], "AFFAIRE")
        self.assertEqual(item["resale"], 470)
        self.assertEqual(item["all_in"], 300)
        self.assertEqual(item["margin"], 170)
        self.assertEqual(item["max_offer"], 270)
        self.assertEqual(item["median_days_to_sell"], 7)
        self.assertEqual(item["sales_with_known_delay"], 5)

    def test_below_target_offer_never_recommends_purchase_at_ask(self):
        item = self.evaluate(asking_price=280)
        self.assertEqual((item["status"], item["margin"], item["max_offer"]), ("A_NEGOCIER", 90, 270))

    def test_cannot_relax_300_cap_or_100_target(self):
        item = self.evaluate(asking_price=301, max_purchase=1000, min_margin=20,
                             verified_sales=tuple(row | {"price": 800} for row in SALES))
        self.assertEqual((item["status"], item["max_offer"], item["min_margin"]), ("A_NEGOCIER", 300, 100))

    def test_exact_evidence_only_and_no_duplicate_comparables(self):
        wrong = SALES[2] | {"exact_model": "Sony A7 III ILCE-7M3 Body"}
        asking = SALES[3] | {"status": "listed"}
        uncertain = SALES[4] | {"verified": "yes"}
        foreign = SALES[4] | {"currency": "USD"}
        item = self.evaluate(verified_sales=(SALES[0], SALES[0], SALES[1], wrong, asking, uncertain, foreign))
        self.assertEqual((item["status"], item["sales_count"]), ("A_VERIFIER", 2))
        self.assertIsNone(item["resale"])
        self.assertIsNone(item["max_offer"])

    def test_distinct_zero_costs_are_valid_but_missing_is_not(self):
        self.assertEqual(self.evaluate(reserves=0)["status"], "AFFAIRE")
        item = self.evaluate(reserves=None)
        self.assertEqual(item["status"], "A_VERIFIER")
        self.assertIsNone(item["margin"])

    def test_part_must_be_deliverable_compatible_priced_and_sourced(self):
        for changes in ({"deliverable": False}, {"exact_compatibility": 1},
                        {"exact_model": "ILCE-7M3"}, {"delivered_cost": None}, {"evidence": ""}, {"currency": "USD"}):
            with self.subTest(changes=changes):
                item = self.evaluate(parts=(PART | changes,))
                self.assertEqual(item["status"], "A_VERIFIER")
                self.assertIsNone(item["max_offer"])

    def test_parts_free_quote_does_not_double_count_labor(self):
        quote = {"exact_model": MODEL, "parts_not_needed": True, "labor_included": True,
                 "delivered_cost": 60, "evidence": "local repair written quote"}
        item = self.evaluate(parts=(), part_free_quote=quote, labor=0)
        self.assertEqual((item["status"], item["parts"], item["costs"]["labor"], item["margin"]),
                         ("AFFAIRE", 0, 60, 180))
        double = self.evaluate(parts=(), part_free_quote=quote, labor=20)
        self.assertEqual((double["status"], double["margin"]), ("A_VERIFIER", None))

    def test_blocking_diagnostic_risk_overrides_complete_economics(self):
        item = self.evaluate(blocking_risks=("Liquide : diagnostic encore inconnu",))
        self.assertEqual(item["status"], "A_VERIFIER")
        self.assertIn("Liquide", item["reason"])
        self.assertIsNone(item["margin"])
        self.assertIsNone(item["max_offer"])

    def test_median_delay_remains_unknown_if_unrecorded(self):
        item = self.evaluate(verified_sales=tuple(row | {"days_to_sell": None} for row in SALES))
        self.assertEqual((item["median_days_to_sell"], item["sales_with_known_delay"]), (None, 0))

    def test_five_exact_sales_required_and_five_delays_for_median(self):
        four = self.evaluate(verified_sales=SALES[:4])
        self.assertEqual((four["status"], four["sales_count"]), ("A_VERIFIER", 4))
        four_delays = self.evaluate(verified_sales=(*SALES[:4], SALES[4] | {"days_to_sell": None}))
        self.assertEqual((four_delays["status"], four_delays["sales_with_known_delay"]), ("AFFAIRE", 4))
        self.assertIsNone(four_delays["median_days_to_sell"])

    def test_no_positive_purchase_price_can_achieve_target(self):
        item = self.evaluate(verified_sales=tuple(row | {"price": 160} for row in SALES))
        self.assertEqual((item["status"], item["max_offer"]), ("HORS_BUDGET", 0))


if __name__ == "__main__":
    unittest.main()

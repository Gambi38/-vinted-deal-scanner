"""Regression tests for the history projection, no filesystem/network needed."""
import unittest
from copy import deepcopy

from history_review import partition_legacy_rows, platforms_in, reclassify_legacy_row


class HistoryReviewTests(unittest.TestCase):
    def test_wiiu_legacy_margin_is_not_repriced(self):
        old = {
            "id": "11253312766", "title": "The légend of zelda breath of the wild wiiu",
            "category": "JEU_SWITCH", "type": "GAME", "product": "Zelda Breath of the Wild",
            "statut": "PISTE", "price": 14.0, "cost": 19.9, "margin": 10.1,
            "roi": 50.8, "resale": 30.0, "score": 3.6, "learned": .8,
            "analysis": {"produit": {"valeur": "Zelda Switch"}, "solidite": 0.6}
        }
        original = deepcopy(old)
        new = reclassify_legacy_row(old)
        self.assertEqual(old, original)
        self.assertEqual(new["history_review"]["code"], "platform_mismatch")
        self.assertEqual(new["history_review"]["observed_platforms"], ["Wii U"])
        self.assertEqual(new["statut"], "A_VERIFIER")
        self.assertEqual(new["price"], 14.0)
        self.assertEqual(new["title"], old["title"])
        for key in ("margin", "resale", "roi", "score", "learned"):
            self.assertIsNone(new[key])
        self.assertIsNone(new["analysis"]["produit"]["valeur"])

    def test_platformless_lot_is_not_a_jackpot(self):
        row = {
            "title": "Lot de 8 Jeux", "category": "JEU_SWITCH", "product_type": "GAME",
            "model": "Lot de 5 jeux Nintendo Switch", "listing_price": "18.0",
            "price_zone": "JACKPOT", "margin_low": "50.9", "resale_low": "75",
            "opportunity_score": "8.7", "statut": "AFFAIRE"
        }
        new = reclassify_legacy_row(row)
        self.assertEqual(new["history_review"]["code"], "lot_platform_unverified")
        self.assertEqual(new["price_zone"], "A_VERIFIER")
        self.assertEqual(new["listing_price"], "18.0")
        self.assertIsNone(new["margin_low"])
        self.assertIsNone(new["resale_low"])
        self.assertIsNone(new["opportunity_score"])

    def test_ambiguous_count_is_not_inferred_from_sequels_or_capacity(self):
        base = {"category": "JEU_SWITCH", "model": "Lot de 5 jeux Nintendo Switch"}
        for title in ("Lot Nintendo Switch Mario Kart 8",
                      "Lot Nintendo Switch 64 Go et 3 jeux",
                      "Lot Switch 5 jeux ou 3 jeux"):
            with self.subTest(title=title):
                reviewed = reclassify_legacy_row(dict(base, title=title))
                self.assertEqual(reviewed["history_review"]["code"], "lot_quantity_unverified")

    def test_keep_only_evidence_backed_lots_rankable(self):
        base = {"category": "JEU_SWITCH", "model": "Lot de 5 jeux Nintendo Switch"}
        row = dict(base, title="Lot Nintendo Switch 5 jeux", id="valid", margin_low="30")
        invalid = dict(base, title="Lot Switch Wii U : 10 jeux", id="mixed")
        ok, review = partition_legacy_rows([invalid, row])
        self.assertEqual(ok, [row])
        self.assertEqual([x["id"] for x in review], ["mixed"])
        self.assertEqual(review[0]["history_review"]["code"], "platform_mixed")

    def test_platform_parsing_is_not_a_substring_match(self):
        self.assertEqual(platforms_in("Nintendo WiiU"), {"WIIU"})
        self.assertEqual(platforms_in("Nintendo Wii-U"), {"WIIU"})
        self.assertEqual(platforms_in("Nintendo Switch 2"), {"SWITCH2"})
        self.assertEqual(platforms_in("Switch & Switch2"), {"SWITCH", "SWITCH2"})

    def test_only_challenge_valuations_we_can_check(self):
        rows = [
            {"title": "Mario Kart Wii U", "category": "JEU_WIIU", "margin": 10},
            {"title": "Switch console avec 2 jeux", "type": "CONSOLE",
             "model": "Nintendo Switch", "margin": 45},
            {"title": "Zelda Breath of the Wild", "type": "GAME", "margin": 5},
            {"title": "Lot en bon état", "type": "ELECTRONICS",
             "model": "Accessoires photo", "margin": 12},
        ]
        ok, review = partition_legacy_rows(rows)
        self.assertEqual(ok, rows)
        self.assertEqual(review, [])

    def test_raw_history_does_not_get_mutated_in_place(self):
        row = {"title": "Lot de 5 jeux Nintendo Switch", "category": "JEU_SWITCH",
               "model": "Mario Kart Nintendo Switch", "type": "GAME", "margin": 20}
        projection = reclassify_legacy_row(row)
        self.assertEqual(projection["history_review"]["code"], "lot_single_valuation")
        self.assertEqual(row["margin"], 20)


if __name__ == "__main__":
    unittest.main()

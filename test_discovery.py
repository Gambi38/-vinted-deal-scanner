import tempfile
import unittest
from pathlib import Path

from discovery import DECOUVERTE, ComparableIndex, ExplorationPlanner, describe, informative_tokens

T0 = 2_000_000_000


def filled(prices, title="Sony Alpha a6000 boitier appareil photo", query="appareil photo"):
    index = ComparableIndex()
    for n, price in enumerate(prices):
        index.add(f"c{n}", f"{title} {['noir', 'gris', 'tbe', 'avec sangle'][n % 4]}", price,
                  query=query, now=T0)
    return index


class RadarTests(unittest.TestCase):
    def test_unusual_gap_becomes_a_discovery_with_evidence(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        found = index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 120, now=T0)
        self.assertEqual(found["statut"], DECOUVERTE)
        self.assertEqual(found["comparables"], 7)
        self.assertEqual(found["mediane"], 310)
        self.assertEqual(len(found["exemples"]), 3)
        self.assertIn("7 annonces semblables", describe(found))

    def test_normal_price_is_not_a_discovery(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 260, now=T0))

    def test_too_few_comparables_proves_nothing(self):
        index = filled([300, 320, 310])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 50, now=T0))

    def test_small_absolute_gap_is_ignored(self):
        index = filled([20, 22, 21, 19, 23, 20], title="Livre Harry Potter tome coffret")
        self.assertIsNone(index.evaluate("x", "Livre Harry Potter tome coffret", 9, now=T0))

    def test_wide_spread_market_is_not_an_anomaly(self):
        index = filled([40, 400, 90, 350, 60, 300, 120])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 70, now=T0))

    def test_accessories_and_broken_items_are_not_the_product(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        for title in ("Sony Alpha a6000 boitier appareil photo HS",
                      "Housse Sony Alpha a6000 appareil photo",
                      "Sony Alpha a6000 boite vide appareil photo"):
            with self.subTest(title=title):
                self.assertIsNone(index.evaluate("x", title, 30, now=T0))
        index.add("acc", "Chargeur Sony Alpha a6000", 10)
        self.assertNotIn("acc", index.entries)

    def test_console_alone_is_not_compared_to_complete_consoles(self):
        index = ComparableIndex()
        for n, price in enumerate([300, 320, 310, 290, 330, 305, 315]):
            index.add(f"c{n}", f"Nintendo Switch OLED blanche complète {['a', 'b', 'c', 'd'][n % 4]}", price, now=T0)
        # Une console seule n'a pas le même prix normal : pas de faux écart.
        self.assertIsNone(index.evaluate("x", "Nintendo Switch OLED blanche console seule", 150, now=T0))
        self.assertIsNotNone(index.evaluate("y", "Nintendo Switch OLED blanche complète", 120, now=T0))

    def test_game_is_not_compared_to_consoles_of_the_same_brand(self):
        # Relevé en réel le 18/12/2026 : « Gears of war 4 xbox one » à 5 €
        # comparé à des « Xbox One S » à 80-130 €.
        index = ComparableIndex()
        for n, (title, price) in enumerate([("Xbox one S", 80), ("Xbox one", 130), ("Xbox one s", 80),
                                            ("Xbox One S", 100), ("Xbox one s", 130), ("Xbox one S", 90),
                                            ("Xbox one", 110)]):
            index.add(f"c{n}", title, price, now=T0)
        self.assertIsNone(index.evaluate("x", "Gears of war 4 xbox one", 5, now=T0))

    def test_implausible_discount_is_not_a_discovery(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 30, now=T0))

    def test_different_products_are_not_comparable(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        self.assertIsNone(index.evaluate("x", "Canon EOS 2000D appareil photo", 120, now=T0))

    def test_tokens(self):
        self.assertEqual(informative_tokens("Le iPhone 13 de 128 Go en très bon état"),
                         frozenset({"iphone", "128", "go"}))

    def test_language_alias_recovers_real_off_list_model(self):
        index = filled([310, 320, 330, 300, 290, 300, 310],
                       title="Sony Alpha A6000 boitier appareil photo")
        found = index.evaluate("candidate", "Sony A 6000 fototoestel", 130, now=T0)
        self.assertEqual(found["price_basis"], "asking_prices")
        self.assertEqual(found["competitive_ask"], 300)

    def test_variants_and_capacity_are_not_comparable(self):
        for reference, candidate in [
            ("Apple iPad Pro 11 128 Go", "Apple iPad Pro 12 128 Go"),
            ("Apple iPad Pro 11 128 Go", "Apple iPad Pro 11 256 Go"),
            ("Apple iPad Pro 11 128 Go", "Apple iPad Pro 11"),
            ("Xbox One X console", "Xbox One S console"),
            ("Nintendo Wii U blanche console", "Nintendo Wii blanche console"),
            ("Nintendo Switch OLED Nintendo console", "Nintendo Switch Lite Nintendo console"),
        ]:
            with self.subTest(candidate=candidate):
                index = filled([310, 320, 330, 300, 290, 300, 310], reference)
                self.assertEqual(index.comparables("x", candidate, now=T0), [])

    def test_repeated_seller_non_eur_and_stale_observations(self):
        index = ComparableIndex()
        title = "Sony Alpha A6000 boitier"
        for i in range(10):
            index.add(f"s{i}", title, 300 + i, now=T0, seller_id="same")
        index.add("old", title, 310, now=T0 - 20 * 86400)
        index.add("usd", title, 310, now=T0, currency="USD")
        index.add("gone", title, 310, now=T0)
        index.add("gone", title, 310, now=T0, status="sold")
        index.add("nan", title, float("nan"), now=T0)
        self.assertEqual(len(index.comparables("x", title, now=T0)), 1)
        self.assertEqual(index.comparables("x", title, now=T0, seller_id="same"), [])
        self.assertIsNone(index.evaluate("x", title, 150, now=T0))

    def test_gap_must_survive_competitive_listings(self):
        index = filled([140, 150, 300, 310, 315, 320, 330])
        self.assertIsNone(index.evaluate("x", "Sony Alpha A6000", 145, now=T0))

    def test_candidate_itself_must_be_eur_and_not_known_unavailable(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        title = "Sony Alpha a6000 boitier appareil photo"
        self.assertIsNotNone(index.evaluate("x", title, 120, now=T0))
        for metadata in ({"currency": "USD"}, {"status": "sold"}, {"status": "reserved"}):
            self.assertIsNone(index.evaluate("x", title, 120, now=T0, **metadata))

    def test_candidate_itself_requires_eur_and_active(self):
        index = filled([300, 305, 310, 315, 320, 325])
        title = "Sony Alpha A6000 boitier appareil photo"
        self.assertIsNotNone(index.evaluate("x", title, 120, now=T0, currency="EUR", status="active"))
        self.assertIsNone(index.evaluate("x", title, 120, now=T0, currency="USD"))
        self.assertIsNone(index.evaluate("x", title, 120, now=T0, status="reserved"))

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "comparables.json"
            index = filled([300, 320, 310, 290, 330, 305, 315])
            index.path = path
            index.save(now=T0)
            again = ComparableIndex(path)
            self.assertEqual(len(again), 7)
            self.assertIsNotNone(again.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 120, now=T0))


class ExplorationTests(unittest.TestCase):
    def test_least_known_queries_go_first(self):
        index = filled([300] * 7, query="appareil photo")
        planner = ExplorationPlanner()
        planner.mark("drone", now=T0)
        picks = planner.pick(["appareil photo", "drone", "lego"], 2, index)
        self.assertEqual(picks, ["appareil photo", "lego"])   # jamais explorées d'abord
        planner.mark("appareil photo", now=T0 + 10)
        planner.mark("lego", now=T0 + 20)
        self.assertEqual(planner.pick(["appareil photo", "drone", "lego"], 1, index), ["drone"])

    def test_zero_slots(self):
        self.assertEqual(ExplorationPlanner().pick(["lego"], 0), [])


if __name__ == "__main__":
    unittest.main()

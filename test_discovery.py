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
        found = index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 120)
        self.assertEqual(found["statut"], DECOUVERTE)
        self.assertEqual(found["comparables"], 7)
        self.assertEqual(found["mediane"], 310)
        self.assertEqual(len(found["exemples"]), 3)
        self.assertIn("7 annonces semblables", describe(found))

    def test_normal_price_is_not_a_discovery(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 260))

    def test_too_few_comparables_proves_nothing(self):
        index = filled([300, 320, 310])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 50))

    def test_small_absolute_gap_is_ignored(self):
        index = filled([20, 22, 21, 19, 23, 20], title="Livre Harry Potter tome coffret")
        self.assertIsNone(index.evaluate("x", "Livre Harry Potter tome coffret", 9))

    def test_wide_spread_market_is_not_an_anomaly(self):
        index = filled([40, 400, 90, 350, 60, 300, 120])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 70))

    def test_accessories_and_broken_items_are_not_the_product(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        for title in ("Sony Alpha a6000 boitier appareil photo HS",
                      "Housse Sony Alpha a6000 appareil photo",
                      "Sony Alpha a6000 boite vide appareil photo"):
            with self.subTest(title=title):
                self.assertIsNone(index.evaluate("x", title, 30))
        index.add("acc", "Chargeur Sony Alpha a6000", 10)
        self.assertNotIn("acc", index.entries)

    def test_console_alone_is_not_compared_to_complete_consoles(self):
        index = ComparableIndex()
        for n, price in enumerate([300, 320, 310, 290, 330, 305, 315]):
            index.add(f"c{n}", f"Nintendo Switch OLED blanche complète {['a', 'b', 'c', 'd'][n % 4]}", price)
        # Une console seule n'a pas le même prix normal : pas de faux écart.
        self.assertIsNone(index.evaluate("x", "Nintendo Switch OLED blanche console seule", 150))
        self.assertIsNotNone(index.evaluate("y", "Nintendo Switch OLED blanche complète", 120))

    def test_game_is_not_compared_to_consoles_of_the_same_brand(self):
        # Relevé en réel le 18/12/2026 : « Gears of war 4 xbox one » à 5 €
        # comparé à des « Xbox One S » à 80-130 €.
        index = ComparableIndex()
        for n, (title, price) in enumerate([("Xbox one S", 80), ("Xbox one", 130), ("Xbox one s", 80),
                                            ("Xbox One S", 100), ("Xbox one s", 130), ("Xbox one S", 90),
                                            ("Xbox one", 110)]):
            index.add(f"c{n}", title, price)
        self.assertIsNone(index.evaluate("x", "Gears of war 4 xbox one", 5))

    def test_implausible_discount_is_not_a_discovery(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        self.assertIsNone(index.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 30))

    def test_different_products_are_not_comparable(self):
        index = filled([300, 320, 310, 290, 330, 305, 315])
        self.assertIsNone(index.evaluate("x", "Canon EOS 2000D appareil photo", 120))

    def test_tokens(self):
        self.assertEqual(informative_tokens("Le iPhone 13 de 128 Go en très bon état"),
                         frozenset({"iphone", "128", "go"}))

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "comparables.json"
            index = filled([300, 320, 310, 290, 330, 305, 315])
            index.path = path
            index.save(now=T0)
            again = ComparableIndex(path)
            self.assertEqual(len(again), 7)
            self.assertIsNotNone(again.evaluate("x", "Sony Alpha a6000 boitier appareil photo", 120))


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

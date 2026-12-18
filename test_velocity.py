import tempfile
import unittest
from pathlib import Path

from velocity import SalesVelocity, describe_speed

T0 = 1_000_000.0


def rows(*ids, price=20.0):
    return [{"id": i, "price": price, "title": f"annonce {i}"} for i in ids]


class SalesVelocityTests(unittest.TestCase):
    def test_item_missing_while_older_item_still_shown_is_vanished(self):
        v = SalesVelocity()
        v.observe("q", rows("a"), now=T0)
        v.observe("q", rows("c", "b", "a"), now=T0 + 60)
        events = v.observe("q", rows("d", "c", "a"), now=T0 + 300)
        self.assertEqual([e["id"] for e in events], ["b"])
        self.assertTrue(events[0]["fast"])

    def test_listing_already_online_at_first_look_is_never_fast(self):
        v = SalesVelocity()
        v.observe("q", rows("b", "a"), now=T0)   # « b » en ligne depuis ? jours
        events = v.observe("q", rows("a"), now=T0 + 60)
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["fast"])

    def test_item_pushed_off_the_page_is_not_vanished(self):
        v = SalesVelocity()
        v.observe("q", rows("c", "b", "a"), now=T0)
        # « a » sort par le bas parce que des annonces plus récentes arrivent.
        self.assertEqual(v.observe("q", rows("e", "d", "c", "b"), now=T0 + 60), [])

    def test_slow_when_still_online_after_threshold(self):
        v = SalesVelocity(fast_minutes=30)
        v.observe("q", rows("b", "a"), now=T0)
        v.tag("a", "Switch OLED")
        v.observe("q", rows("b", "a"), now=T0 + 31 * 60)
        stats = v.product_stats("Switch OLED")
        self.assertEqual((stats["fast"], stats["samples"]), (0, 1))

    def test_created_timestamp_bounds_lifetime(self):
        v = SalesVelocity(fast_minutes=30)
        rows_with_age = [
            {"id": "b", "price": 10, "created": T0 - 3600},
            {"id": "a", "price": 10, "created": T0 - 4000},
        ]
        v.observe("q", rows_with_age, now=T0)
        events = v.observe("q", rows_with_age[1:], now=T0 + 60)
        self.assertFalse(events[0]["fast"])   # en ligne depuis plus d'une heure

    def test_stats_rank_fast_sellers_and_report_fast_price(self):
        v = SalesVelocity()
        now = T0
        for n in range(5):
            ids = [f"fast{n}", f"slow{n}", f"anchor{n}"]
            v.observe(f"q{n}", rows(f"anchor{n}"), now=now - 60)
            v.observe(f"q{n}", rows(*ids, price=30 + n), now=now)
            v.tag(f"fast{n}", "PS5")
            v.tag(f"slow{n}", "Wii")
            v.observe(f"q{n}", rows(f"slow{n}", f"anchor{n}"), now=now + 120)
            v.observe(f"q{n}", rows(f"slow{n}", f"anchor{n}"), now=now + 3600)
        ps5, wii = v.product_stats("PS5"), v.product_stats("Wii")
        self.assertGreater(ps5["fast_rate"], 0.6)
        self.assertLess(wii["fast_rate"], 0.2)
        self.assertEqual(ps5["fast_price"], 32.0)
        self.assertEqual(v.summary()[0]["product"], "PS5")
        self.assertIn("5/5", describe_speed(ps5))

    def test_each_listing_is_identified_only_once(self):
        v = SalesVelocity()
        v.observe("q", rows("b", "a"), now=T0)
        self.assertTrue(v.needs_product("a"))
        v.tag("a", "PS5")
        v.mark_unknown("b")
        self.assertFalse(v.needs_product("a"))
        self.assertFalse(v.needs_product("b"))
        self.assertFalse(v.needs_product("absente"))

    def test_retagging_moves_listing_between_products(self):
        v = SalesVelocity(fast_minutes=30)
        v.observe("q", rows("a"), now=T0)
        v.tag("a", "Wii")
        v.tag("a", "Wii U")
        v.observe("q", rows("a"), now=T0 + 3600)
        self.assertIsNone(v.product_stats("Wii"))
        self.assertEqual(v.product_stats("Wii U")["samples"], 1)

    def test_state_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v.json"
            v = SalesVelocity(path)
            v.observe("q", rows("a"), now=T0 - 30)
            v.observe("q", rows("b", "a"), now=T0)
            v.tag("b", "X")
            v.save(now=T0)
            again = SalesVelocity(path)
            events = again.observe("q", rows("a"), now=T0 + 60)
            self.assertEqual(events[0]["product"], "X")


if __name__ == "__main__":
    unittest.main()

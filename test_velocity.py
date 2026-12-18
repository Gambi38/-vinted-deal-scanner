import tempfile
import unittest
from pathlib import Path

from item_status import ONLINE, REMOVED, RESERVED, SOLD, parse_item_status
from velocity import SalesVelocity, describe_speed

T0 = 1_000_000.0


def rows(*ids, price=20.0):
    return [{"id": i, "price": price, "title": f"annonce {i}"} for i in ids]


def watched():
    """« b » publiée après la première lecture : âge connu."""
    v = SalesVelocity(fast_minutes=30)
    v.observe("q", rows("a"), now=T0)
    v.observe("q", rows("c", "b", "a"), now=T0 + 60)
    v.tag("b", "PS5")
    return v


class VanishTests(unittest.TestCase):
    def test_vanished_listing_is_unknown_not_sold(self):
        v = watched()
        events = v.observe("q", rows("d", "c", "a"), now=T0 + 300)
        self.assertEqual([e["id"] for e in events], ["b"])
        self.assertEqual(events[0]["status"], "inconnue")
        self.assertFalse(events[0]["fast"])
        stats = v.product_stats("PS5")
        self.assertEqual((stats["fast"], stats["sold"], stats["unknown"]), (0, 0, 1))

    def test_pushed_off_the_page_is_not_vanished(self):
        v = SalesVelocity()
        v.observe("q", rows("c", "b", "a"), now=T0)
        self.assertEqual(v.observe("q", rows("e", "d", "c", "b"), now=T0 + 60), [])

    def test_reappearing_listing_was_a_false_alarm(self):
        v = watched()
        v.observe("q", rows("d", "c", "a"), now=T0 + 300)
        v.observe("q2", rows("b"), now=T0 + 400)
        self.assertEqual(v.events[-1]["status"], ONLINE)
        self.assertEqual(v.pending_checks(), [])


class ConfirmationTests(unittest.TestCase):
    def test_confirmed_sale_within_30_min_is_fast(self):
        v = watched()
        v.observe("q", rows("d", "c", "a"), now=T0 + 300)
        self.assertEqual(v.pending_checks(), ["b"])
        v.confirm("b", SOLD, now=T0 + 400)
        stats = v.product_stats("PS5")
        self.assertEqual((stats["fast"], stats["sold"], stats["samples"]), (1, 1, 1))
        self.assertTrue(v.events[-1]["fast"])
        self.assertEqual(v.events[-1]["status"], SOLD)

    def test_still_online_page_reverts_the_listing(self):
        v = watched()
        v.observe("q", rows("d", "c", "a"), now=T0 + 300)
        v.confirm("b", ONLINE, now=T0 + 400)
        stats = v.product_stats("PS5")
        self.assertEqual((stats["sold"], stats["unknown"]), (0, 0))
        self.assertEqual(v.events[-1]["status"], ONLINE)

    def test_reserved_and_removed_never_count_as_sales(self):
        for status in (RESERVED, REMOVED):
            with self.subTest(status=status):
                v = watched()
                v.observe("q", rows("d", "c", "a"), now=T0 + 300)
                v.confirm("b", status, now=T0 + 400)
                stats = v.product_stats("PS5")
                self.assertEqual((stats["fast"], stats["sold"], stats["samples"]), (0, 0, 0))

    def test_listing_already_online_at_first_look_is_never_fast(self):
        v = SalesVelocity()
        v.observe("q", rows("b", "a"), now=T0)
        v.tag("b", "X")
        v.observe("q", rows("a"), now=T0 + 60)
        v.confirm("b", SOLD, now=T0 + 120)
        stats = v.product_stats("X")
        self.assertEqual((stats["fast"], stats["sold"]), (0, 1))

    def test_slow_when_still_online_after_threshold(self):
        v = SalesVelocity(fast_minutes=30)
        v.observe("q", rows("b", "a"), now=T0)
        v.tag("a", "Switch OLED")
        v.observe("q", rows("b", "a"), now=T0 + 31 * 60)
        stats = v.product_stats("Switch OLED")
        self.assertEqual((stats["fast"], stats["samples"]), (0, 1))

    def test_stats_rank_fast_sellers_and_report_fast_price(self):
        v = SalesVelocity()
        for n in range(5):
            q = f"q{n}"
            v.observe(q, rows(f"anchor{n}"), now=T0 - 60)
            v.observe(q, rows(f"fast{n}", f"slow{n}", f"anchor{n}", price=30 + n), now=T0)
            v.tag(f"fast{n}", "PS5")
            v.tag(f"slow{n}", "Wii")
            v.observe(q, rows(f"slow{n}", f"anchor{n}"), now=T0 + 120)
            v.confirm(f"fast{n}", SOLD, now=T0 + 200)
            v.observe(q, rows(f"slow{n}", f"anchor{n}"), now=T0 + 3600)
        ps5, wii = v.product_stats("PS5"), v.product_stats("Wii")
        self.assertGreater(ps5["fast_rate"], 0.6)
        self.assertLess(wii["fast_rate"], 0.2)
        self.assertEqual(ps5["fast_price"], 32.0)
        self.assertEqual(v.summary()[0]["product"], "PS5")
        self.assertIn("5/5", describe_speed(ps5))
        self.assertIn("confirmé", describe_speed(ps5))

    def test_each_listing_is_identified_only_once(self):
        v = SalesVelocity()
        v.observe("q", rows("b", "a"), now=T0)
        self.assertTrue(v.needs_product("a"))
        v.tag("a", "PS5")
        v.mark_unknown("b")
        self.assertFalse(v.needs_product("a"))
        self.assertFalse(v.needs_product("b"))
        self.assertFalse(v.needs_product("absente"))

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
            self.assertEqual(again.pending_checks(), ["b"])


class ItemStatusTests(unittest.TestCase):
    """Drapeaux tels qu'ils apparaissent dans la page (échappés)."""

    def page(self, closed, reserved=False, hidden=False, can_buy=None):
        can_buy = (not closed) if can_buy is None else can_buy
        flags = {"is_closed": closed, "is_reserved": reserved,
                 "is_hidden": hidden, "can_buy": can_buy}
        return "".join(f'\\"{k}\\":{str(v).lower()},' for k, v in flags.items())

    def test_statuses(self):
        self.assertEqual(parse_item_status(self.page(True)), SOLD)
        self.assertEqual(parse_item_status(self.page(False)), ONLINE)
        self.assertEqual(parse_item_status(self.page(False, reserved=True, can_buy=False)), RESERVED)
        self.assertEqual(parse_item_status(self.page(False, hidden=True)), REMOVED)
        self.assertEqual(parse_item_status("", 404), REMOVED)

    def test_unreadable_page_concludes_nothing(self):
        self.assertIsNone(parse_item_status("<html>vérification</html>"))
        self.assertIsNone(parse_item_status("", 429))


if __name__ == "__main__":
    unittest.main()

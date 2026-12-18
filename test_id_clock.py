import tempfile
import unittest
from pathlib import Path

from id_clock import DEFAULT_RATE, IdClock

T0 = 2_000_000_000.0


class IdClockTests(unittest.TestCase):
    def test_age_from_distance_to_newest_id(self):
        clock = IdClock()
        clock.observe([1_000_000, 999_000], now=T0)
        # 150 annonces/s : 27 000 numéros d'écart = 3 minutes.
        created = clock.created_at(1_000_000 - 27_000, now=T0)
        self.assertAlmostEqual(T0 - created, 180, delta=1)

    def test_frontier_moves_forward_with_time(self):
        clock = IdClock()
        clock.observe([1_000_000], now=T0)
        created = clock.created_at(1_000_000, now=T0 + 600)
        self.assertAlmostEqual(T0 + 600 - created, 600, delta=1)

    def test_newer_than_frontier_is_age_zero(self):
        clock = IdClock()
        clock.observe([1_000_000], now=T0)
        self.assertEqual(clock.created_at(2_000_000, now=T0), T0)

    def test_no_reference_means_unknown(self):
        self.assertIsNone(IdClock().created_at(123, now=T0))

    def test_rate_recalibrates_over_hours(self):
        clock = IdClock()
        clock.observe([1_000_000], now=T0)
        clock.observe([1_000_000 + 300 * 4 * 3600], now=T0 + 4 * 3600)
        self.assertAlmostEqual(clock.rate(), 300, delta=1)

    def test_short_history_keeps_default_rate(self):
        clock = IdClock()
        clock.observe([1_000_000], now=T0)
        clock.observe([1_900_000], now=T0 + 60)
        self.assertEqual(clock.rate(), DEFAULT_RATE)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clock.json"
            clock = IdClock(path)
            clock.observe([5_000_000], now=T0)
            clock.save(now=T0)
            self.assertIsNotNone(IdClock(path).created_at(4_000_000, now=T0))


if __name__ == "__main__":
    unittest.main()

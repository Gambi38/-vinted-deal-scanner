import unittest
from aiohttp import web
import dashboard
import repair_mode as rm
import repair_scanner as rs
from test_repair_mode import catalog

class RepairPriceFilterTests(unittest.TestCase):
    def test_dashboard_sends_all_filters(self):
        _, argv, repeat, _ = dashboard.build_command("repair", {"min_price": 25, "max_price": 180, "min_margin": 125})
        self.assertEqual(argv[-7:], ["--min-price", "25", "--max-price", "180", "--min-margin", "125", "--once"])
        self.assertFalse(repeat)
        for payload in ({"min_price": 100, "max_price": 20}, {"max_price": 0}, {"min_margin": "nan"}):
            with self.assertRaises(web.HTTPBadRequest):
                dashboard.build_command("repair", payload)

    def test_filters_cannot_relax_existing_rules(self):
        c = catalog()
        a = rs.apply_price_limits(c, 500, 10)
        self.assertEqual(a["regles"], c["regles"])
        b = rs.apply_price_limits(c, 150, 125)
        self.assertEqual(b["regles"]["achat_max"], 150)
        self.assertEqual(b["regles"]["marge_min"], 125)

    def test_outside_price_range_is_not_marked_seen(self):
        c = rs.apply_price_limits(catalog(), 150)
        data = [{"id": i, "price": n, "title": "PS5 lecteur HS"} for i,n in ((1,39),(2,40),(3,150),(4,151))]
        seen = {}
        stats = {"lues":0,"deja_vues":0,"trop_anciennes":0,"hors_mode":0}
        rows = rs.evaluate_items(data, c, seen, 72, 2_000_000_000, stats, min_price=40)
        self.assertEqual([x["id"] for x in rows], ["2","3"])
        self.assertEqual(stats["hors_prix"], 2)
        self.assertEqual(set(seen), {"2","3"})


import asyncio
import json
import unittest
from datetime import datetime, timezone

import repair_mode as rm
import repair_scanner as rs


class FreshnessTests(unittest.TestCase):
    def test_reads_real_iso_and_epoch_ms(self):
        now = datetime(2026, 12, 18, 8, tzinfo=timezone.utc).timestamp()
        self.assertEqual(rs._age_hours({"created_at": "2026-12-18T07:30:00+00:00"}, now), 0.5)
        self.assertEqual(rs._age_hours({"created_at_ts": int((now-3600)*1000)}, now), 1)
        self.assertIsNone(rs._age_hours({"created_at": "bad", "created_at_ts": float("inf")}, now))

    def test_one_uncertain_slot_prioritises_recent_without_forgetting_rest(self):
        rows = [{"id":"a", "age_minutes":80},
                {"id":"b", "age_minutes":9},
                {"id":"c", "age_minutes":500, "age_a_verifier":True},
                {"id":"d", "age_minutes":100}]
        self.assertEqual([x["id"] for x in rs.prioritize_fresh_details(rows, 3)], ["b","a","c","d"])

    def test_borderline_estimates_can_be_corrected_by_live_date(self):
        now = datetime(2026, 12, 18, 8, tzinfo=timezone.utc).timestamp()
        c = rm.load_catalog()
        info = {"title":"Visseuse Festool T18+ mandrin bloqué","price":60}
        items = [{**info, "id":"a", "created_at_ts":now-25*3600, "created_estimated":True},
                 {**info, "id":"b", "created_at_ts":now-25*3600}]
        seen = {}
        stats = {"lues":0, "deja_vues":0, "trop_anciennes":0,"hors_mode":0}
        rows = rs.evaluate_items(items,c,seen,24,now,stats)
        self.assertEqual([r["id"] for r in rows], ["a"])
        self.assertNotIn("a",seen)
        self.assertIn("b",seen)
        self.assertEqual(stats["dates_a_verifier"],1)
        class Reader:
            stopped = None
            async def item_page(self, id, limiter):
                d = {"@type":"Product","name":info["title"],"description":"Le mandrin est bloqué","offers":{"price":60}}
                data = '<script type="application/ld+json">'+json.dumps(d)+'</script>{"can_buy":true,"is_closed":false}'
                return 200,data+r'\"code\":\"upload_date\",\"data\":{\"title\":\"Ajouté\",\"value\":\"Il y a 2 heures\"'
        merged, checked = asyncio.run(rs.investigate_candidates(rows,Reader(),None,c,4,max_age_hours=24))
        self.assertEqual(checked,1)
        self.assertEqual([r["age_minutes"] for r in merged],[120])
        self.assertEqual(merged[0]["age_source"],"fiche")
        self.assertIsNone(merged[0]["plafond"])

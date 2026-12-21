import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import dashboard
import repair_mode as rm
import repair_scanner as rs


class FakeReader:
    def __init__(self, rows_by_query):
        self.rows_by_query = rows_by_query
        self.calls = []

    async def read(self, query, price_to, page, size, limiter, stats, *, catalog_ids):
        self.calls.append((query, catalog_ids))
        return self.rows_by_query.get(query, [])


class RepairPipelineTest(unittest.IsolatedAsyncioTestCase):
    async def test_description_only_fault_survives_generic_then_fault_query(self):
        title = 'ThinkPad T480'
        listing = {'id': '1234', 'title': title, 'price': 80, 'created_at_ts': time.time()}
        reader = FakeReader({'thinkpad t480': [listing], 'thinkpad t480 hs': [listing]})
        expected_calls = [('thinkpad t480', ()), ('thinkpad t480 hs', ())]
        seen = {}
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            with patch.object(rs, 'RESULTS_PATH', data_dir / 'reparations.jsonl'),                  patch.object(dashboard, 'DATA_DIR', data_dir), patch.object(rs, 'notify'):
                stats = await rs.run_cycle(reader, None, rm.load_catalog(), seen, 72, targets=expected_calls)
                cards = dashboard.read_repairs()
        self.assertEqual(reader.calls, expected_calls)
        self.assertEqual(stats['lues'], 2)
        self.assertEqual(stats.get(rm.A_VERIFIER, 0), 1)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]['product'], 'Lenovo ThinkPad T480')
        self.assertEqual(cards[0]['repair_status'], rm.A_VERIFIER)
        self.assertIsNone(cards[0]['max_offer'])


if __name__ == '__main__':
    unittest.main()

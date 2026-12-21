import unittest
import repair_mode as rm
from repair_scanner import OPEN_QUERIES, balanced_targets, open_repair_targets

class BalancedQueriesTests(unittest.TestCase):
    def test_pc_cycle_mixes_searches_with_same_budget(self):
        c=rm.load_catalog()
        selected, total=balanced_targets(c,"pc")
        self.assertEqual(len(selected),16)
        self.assertEqual(len(set(selected)),16)
        self.assertEqual(sum(rm.is_fault_query(q,c) for q,_ in selected),8)
        self.assertIn(("thinkpad t480",()),selected)
        self.assertTrue(all(not ids for _,ids in selected))
        self.assertGreater(total,16)
        next_batch,_=balanced_targets(c,"pc",8)
        self.assertNotEqual(selected,next_batch)

    def test_open_other_covers_varying_non_catalogue_families(self):
        c = rm.load_catalog()
        selected = set()
        for offset in range(0, len(OPEN_QUERIES["other"]), 12):
            rows, planned = open_repair_targets(c, "other", offset=offset, budget=12)
            self.assertLessEqual(len(rows), 12)
            self.assertEqual(planned, len(OPEN_QUERIES["other"]))
            selected.update(q for q, _ in rows)
        self.assertEqual(selected, set(OPEN_QUERIES["other"]))
        self.assertIn("tondeuse en panne", selected)
        result = rm.evaluate("Tondeuse Bosch CityMower 18V pour pièces", 40, c,
                             extra_text="Le moteur ne démarre pas.")
        self.assertEqual((result["famille"], result["enquete"]["family"]), ("other", "garden_tool"))
        self.assertIsNone(result["plafond"])

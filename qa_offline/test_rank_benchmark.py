"""Deterministic, synthetic-only tests for the human-label benchmark."""
import unittest
from .rank_benchmark import evaluate_csv, template_csv

CUTOFF = "2026-12-19T10:00:00+01:00"


def sample(unknown=1):
    output = [template_csv().strip(),
              "2026-12-18T09:00:00Z,900,available,yes,1000,999,999"]
    for i in range(60):
        av = "unknown" if i < unknown else "available"
        margin = "135" if i >= 45 else "58"
        output.append(f"2026-12-19T09:00:00Z,{i + 1},{av},yes,{margin},{60 - i},{i + 1}")
    return "\n".join(output)


class RankBenchmarkTests(unittest.TestCase):
    def test_exact_metrics_and_boundary_to_holdout(self):
        r = evaluate_csv(sample(), cutoff=CUTOFF, synthetic=True)
        self.assertEqual(r["status"], "synthetic_only")
        self.assertEqual(r["development_rows"], 1)
        self.assertEqual(r["holdout_known"], 59)
        self.assertEqual(r["holdout_relevant"], 15)
        self.assertEqual(r["old"]["precision_at_10_known"], 0)
        self.assertEqual(r["old"]["top10_known"], 9)
        self.assertEqual(r["old"]["top10_unknown"], 1)
        self.assertEqual(r["new"]["precision_at_10_known"], 1)
        self.assertAlmostEqual(r["new"]["recall_at_10_known"], 10 / 15)

    def test_fewer_than_fifty_known_is_not_comparable(self):
        r = evaluate_csv(sample(unknown=11), cutoff=CUTOFF)
        self.assertEqual(r["holdout_known"], 49)
        self.assertEqual(r["status"], "insufficient_data")
        self.assertIsNone(r["new"]["precision_at_10_known"])
        self.assertIsNone(r["new"]["recall_at_10_known"])

    def test_empty_template(self):
        r = evaluate_csv(template_csv())
        self.assertEqual(r["status"], "insufficient_data")
        self.assertEqual(r["holdout_rows"], 0)
        self.assertIsNone(r["cutoff_utc"])

    def test_single_timestamp_can_never_be_time_forward(self):
        r = evaluate_csv(sample().replace("2026-12-18T09", "2026-12-19T09"))
        self.assertEqual(r["holdout_known"], 60)
        self.assertEqual(r["status"], "insufficient_data")

    def test_duplicate_listing_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate listing"):
            evaluate_csv(sample() + "\n2026-12-20T09:00:00Z,900,available,yes,100,1,1")

    def test_unavailable_unknown_id_and_belgian_excel(self):
        data = sample().replace("60,available,yes,135", "60,unavailable,yes,135")
        data = data.replace("59,available,yes,135", "59,available,unknown,135")
        data = data.replace(",", ";").replace(";135;", ";135,25;")
        r = evaluate_csv("\ufeff" + data, cutoff=CUTOFF)
        self.assertEqual(r["holdout_relevant"], 13)
        self.assertEqual(r["new"]["top10_unknown"], 1)
        self.assertAlmostEqual(r["new"]["precision_at_10_known"], 8 / 9)

    def test_rejects_nonfinite_and_non_iso_times(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            evaluate_csv(sample().replace(",135,", ",NaN,", 1))
        with self.assertRaisesRegex(ValueError, "UTC offset"):
            evaluate_csv(sample().replace("T09:00:00Z", "T09:00:00", 1))

    def test_deterministic_ties_and_defined_recall(self):
        lines = sample().splitlines()
        tied = [row.rsplit(",", 1)[0] + ",1" for row in lines[2:]]
        r = evaluate_csv("\n".join(lines[:2] + list(reversed(tied))), cutoff=CUTOFF)
        self.assertEqual(r["new"]["top10_unknown"], 1)
        self.assertEqual(r["new"]["recall_at_10_known"], 0)


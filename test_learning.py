import json
import random
import tempfile
import unittest
from pathlib import Path

import learning as lr


class Tmp:
    def __enter__(self):
        self.dir = tempfile.TemporaryDirectory()
        base = Path(self.dir.name)
        self.paths = {k: base / f"{k}.jsonl" for k in ("decisions", "achats")}
        self.model = base / "modele.json"
        return self

    def __exit__(self, *exc):
        self.dir.cleanup()

    def write(self, key, rows):
        self.paths[key].write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def run(self):
        return lr.evaluate_and_train(self.paths["decisions"], self.paths["achats"], self.model)


def decisions(days=12, per_day=30, signal=True, seed=3):
    """Le tri actuel favorise le score ; en réalité, les bonnes pistes sont les
    produits qui partent vite (signal=True) — ou rien de prévisible (False)."""
    rng = random.Random(seed)
    rows = []
    for day in range(days):
        for n in range(per_day):
            fast = rng.random()
            score = rng.uniform(3, 10)
            good = (fast > 0.6) if signal else (rng.random() < 0.3)
            rows.append({
                "item_id": f"{day}-{n}", "at": f"2026-12-{day + 1:02d}T10:{n:02d}:00+00:00",
                "motif": "bonne_piste" if good else rng.choice(
                    ["mauvais_modele", "marge_insuffisante", "deja_vendue"]),
                "snapshot": {"source": "scanner", "score": round(score, 1), "margin": 30,
                             "fast_rate": round(fast, 2), "fast_samples": 10, "price": 40,
                             "product": f"P{n % 4}"},
            })
    return rows


class LabelTests(unittest.TestCase):
    def test_motifs_and_real_purchases_become_labels(self):
        with Tmp() as t:
            t.write("decisions", [
                {"item_id": "1", "at": "2026-12-01", "motif": "bonne_piste", "snapshot": {"price": 10}},
                {"item_id": "2", "at": "2026-12-01", "motif": "deja_vendue", "snapshot": {"price": 10}},
                {"item_id": "3", "at": "2026-12-01", "motif": "bonne_piste", "snapshot": {"price": 10}},
            ])
            t.write("achats", [
                {"item_id": "3", "at": "2026-12-02", "cout_reel": 100},
                {"item_id": "3", "at": "2026-12-09", "revente_finale": 105, "delai_jours": 7},
                {"item_id": "4", "at": "2026-12-02", "cout_reel": 50, "snapshot": {"price": 50}},
            ])
            examples = {e["item_id"]: e for e in lr.labelled_examples(t.paths["decisions"], t.paths["achats"])}
            self.assertEqual(examples["1"]["label"], 1)
            self.assertEqual(examples["2"]["label"], 0)          # plus disponible
            self.assertEqual(examples["3"]["label"], 0)          # bénéfice réel 5 € < 10 €
            self.assertEqual(examples["3"]["motif"], "achat")
            self.assertNotIn("4", examples)                       # pas encore revendu

    def test_two_step_purchase_is_merged(self):
        with Tmp() as t:
            lr.record_purchase("9", {"title": "PS5", "price": 120}, cost=135, path=t.paths["achats"])
            lr.record_purchase("9", resale=260, days=4, path=t.paths["achats"])
            [row] = lr.purchases(t.paths["achats"])
            self.assertEqual((row["cout_reel"], row["revente_finale"], row["profit"]), (135, 260, 125))
            self.assertEqual(row["snapshot"]["title"], "PS5")

    def test_unknown_motif_is_refused(self):
        with Tmp() as t:
            with self.assertRaises(ValueError):
                lr.record_decision("1", "disparue", {}, path=t.paths["decisions"])


class BacktestTests(unittest.TestCase):
    def test_not_enough_data_keeps_current_sort(self):
        with Tmp() as t:
            t.write("decisions", decisions(days=1, per_day=5))
            report = t.run()
            self.assertFalse(report["actif"])
            self.assertIn("Pas assez", report["raison"])
            self.assertIsNone(lr.load_active_model(t.model))

    def test_learned_sort_beats_current_sort_on_unseen_days_and_is_activated(self):
        with Tmp() as t:
            t.write("decisions", decisions(signal=True))
            report = t.run()
            self.assertGreater(report["nouveau"]["touches"], report["ancien"]["touches"])
            self.assertTrue(report["actif"])
            self.assertIsNotNone(lr.load_active_model(t.model))
            self.assertEqual(report["entrainement"] + report["test"], report["exemples"])

    def test_no_real_signal_is_not_activated_by_luck(self):
        activated = 0
        for seed in range(6):
            with Tmp() as t:
                t.write("decisions", decisions(signal=False, seed=seed))
                activated += t.run()["actif"]
        self.assertLessEqual(activated, 1)    # sur du bruit, presque jamais « meilleur »



if __name__ == "__main__":
    unittest.main()

"""Apprendre de tes décisions et de tes achats, et prouver que le tri s'améliore.

Données (à la racine du projet, pour être versionnées avec le reste) :

* decisions.jsonl : une décision par annonce, avec un MOTIF et l'instantané
  de la carte au moment de la décision (prix, marge, score, source…) ;
* achats.jsonl : coût réel, prix final de revente, délai de revente ;
* manquees.jsonl (via missed_listings.py) : annonces que tu as trouvées avant
  le bot ; chacune devient aussi une « bonne piste » dans decisions.jsonl.

Ce qui compte comme « bonne opportunité » (étiquette 1) :
  motif « bonne piste », ou achat revendu avec un bénéfice réel ≥ profit_min.
Étiquette 0 : mauvais modèle, panne trop risquée, marge insuffisante, déjà
  vendue (plus disponible), ou achat revendu sans bénéfice suffisant.
Une annonce DISPARUE n'est jamais une étiquette : statut inconnu, rien appris.

Le modèle de tri (régression logistique, sans dépendance) n'est ACTIVÉ que
s'il bat le classement actuel sur des annonces qu'il n'a pas vues pendant
l'apprentissage (découpage dans le temps : les 30 % les plus récentes).
Score à battre : combien d'opportunités encore disponibles et réellement
rentables sont dans les 10 premières de chaque journée — pas le nombre
d'alertes envoyées.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DECISIONS_PATH = ROOT / "decisions.jsonl"
PURCHASES_PATH = ROOT / "achats.jsonl"
MODEL_PATH = ROOT / "modele_tri.json"

MOTIFS = {
    "bonne_piste": "Bonne piste",
    "mauvais_modele": "Mauvais modèle",
    "panne_risquee": "Panne trop risquée",
    "marge_insuffisante": "Marge insuffisante",
    "deja_vendue": "Annonce déjà vendue",
}
POSITIVE_MOTIFS = {"bonne_piste"}
SNAPSHOT_FIELDS = (
    "source", "title", "price", "cost", "margin", "roi", "resale", "score", "type",
    "product", "zone", "age", "fast_rate", "fast_samples", "max_offer", "parts",
    "repair_status", "ratio", "comparables", "time", "url",
    "statut", "solidite", "valeur", "delai", "doutes",
)
MIN_LABELS, MIN_POSITIVES, TOP_K = 30, 5, 10
DEFAULT_PROFIT_MIN = 10.0


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_jsonl(path):
    rows = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _append_jsonl(path, row):
    path = Path(path)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def snapshot(card):
    """Ce que montrait la carte au moment de la décision (pour rejouer le tri)."""
    return {key: card.get(key) for key in SNAPSHOT_FIELDS if card.get(key) not in (None, "")}


# ------------------------------------------------------------------ enregistrement

def record_decision(item_id, motif, card, path=DECISIONS_PATH):
    if motif not in MOTIFS:
        raise ValueError(f"Motif inconnu : {motif}")
    row = {"item_id": str(item_id), "motif": motif, "at": _now_iso(), "snapshot": snapshot(card)}
    _append_jsonl(path, row)
    return row


def record_purchase(item_id, card=None, cost=None, resale=None, days=None, path=PURCHASES_PATH):
    """Achat en deux temps possibles : le coût à l'achat, puis revente et délai."""
    row = {"item_id": str(item_id), "at": _now_iso()}
    if cost is not None:
        row["cout_reel"] = round(float(cost), 2)
    if resale is not None:
        row["revente_finale"] = round(float(resale), 2)
    if days is not None:
        row["delai_jours"] = round(float(days), 1)
    if card:
        row["snapshot"] = snapshot(card)
    _append_jsonl(path, row)
    return row


def purchases(path=PURCHASES_PATH):
    """Achats fusionnés par annonce (dernières valeurs connues)."""
    merged = {}
    for row in _read_jsonl(path):
        current = merged.setdefault(row.get("item_id"), {"item_id": row.get("item_id")})
        for key, value in row.items():
            if key == "snapshot" and current.get("snapshot"):
                continue
            current[key] = value
    for row in merged.values():
        cost, resale = _num(row.get("cout_reel")), _num(row.get("revente_finale"))
        row["profit"] = round(resale - cost, 2) if cost is not None and resale is not None else None
    return list(merged.values())


# ------------------------------------------------------------------ étiquettes

def labelled_examples(decisions_path=DECISIONS_PATH, purchases_path=PURCHASES_PATH,
                      profit_min=DEFAULT_PROFIT_MIN):
    """(heure, item_id, instantané, étiquette 0/1, motif). Dernière décision gagne ;
    un achat revendu l'emporte sur une décision (c'est le résultat réel)."""
    examples = {}
    for row in _read_jsonl(decisions_path):
        motif = row.get("motif")
        if motif not in MOTIFS or not row.get("snapshot"):
            continue
        examples[row["item_id"]] = {
            "at": row.get("at", ""), "item_id": row["item_id"], "snapshot": row["snapshot"],
            "label": 1 if motif in POSITIVE_MOTIFS else 0, "motif": motif,
        }
    for row in purchases(purchases_path):
        if row.get("profit") is None:
            continue                               # pas encore revendu : rien à apprendre
        snap = row.get("snapshot") or (examples.get(row["item_id"]) or {}).get("snapshot")
        if not snap:
            continue
        examples[row["item_id"]] = {
            "at": (examples.get(row["item_id"]) or {}).get("at") or row.get("at", ""),
            "item_id": row["item_id"], "snapshot": snap,
            "label": 1 if row["profit"] >= profit_min else 0, "motif": "achat",
        }
    return sorted(examples.values(), key=lambda e: e["at"])


# ------------------------------------------------------------------ classements

def baseline_rank(snap):
    """Le classement actuel de l'interface (« Meilleures d'abord ») : la valeur
    (marge prudente × solidité des preuves ÷ délai de revente) quand elle est
    connue, sinon l'ancien score."""
    value = _num(snap.get("valeur"))
    if value is not None:
        return value * 10 + (_num(snap.get("score")) or 5) * 20
    score = _num(snap.get("score")) or 5
    margin = _num(snap.get("margin")) or 0
    fast = (_num(snap.get("fast_rate")) or 0) if (_num(snap.get("fast_samples")) or 0) >= 3 else 0
    zone = snap.get("zone")
    return (score * 100 + min(margin, 200) + fast * 250
            + (75 if zone == "SUPER_JACKPOT" else 35 if zone == "JACKPOT" else 0))


SOURCES = ("scanner", "scalp", "repair", "discovery", "lead", "manquee")
ZONES = ("JACKPOT", "SUPER_JACKPOT", "AFFAIRE", "A_NEGOCIER", "A_VERIFIER", "DECOUVERTE", "PISTE")


def features(snap, product_prior=None):
    price = _num(snap.get("price")) or 0
    margin = _num(snap.get("margin"))
    max_offer = _num(snap.get("max_offer"))
    fast_samples = _num(snap.get("fast_samples")) or 0
    age = _num(snap.get("age"))
    vector = [
        1.0,
        (_num(snap.get("score")) or 5) / 10,
        max(-1.0, min((margin or 0) / 100, 3.0)),
        1.0 if margin is None else 0.0,
        max(-1.0, min((_num(snap.get("roi")) or 0) / 100, 3.0)),
        (min(price / max_offer, 3.0) if max_offer else 1.0),
        1.0 if max_offer is None else 0.0,
        (_num(snap.get("fast_rate")) or 0) if fast_samples >= 3 else 0.0,
        min((age if age is not None else 60) / 120, 3.0),
        _num(snap.get("ratio")) or 0.0,
        math.log1p(price) / 6,
        product_prior if product_prior is not None else 0.0,
        _num(snap.get("solidite")) if _num(snap.get("solidite")) is not None else 0.5,
        min((_num(snap.get("valeur")) or 0) / 100, 3.0),
        min((_num(snap.get("delai")) or 14) / 14, 3.0),
        1.0 if snap.get("doutes") else 0.0,
    ]
    vector += [1.0 if snap.get("source") == s else 0.0 for s in SOURCES]
    vector += [1.0 if z in (snap.get("zone"), snap.get("repair_status"), snap.get("statut")) else 0.0
               for z in ZONES]
    return vector


def _sigmoid(x):
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, x))))


class RankingModel:
    """Régression logistique L2 + a priori par produit (appris sur le train seul)."""

    def __init__(self, weights=None, priors=None, base_rate=0.0):
        self.weights = weights or []
        self.priors = priors or {}
        self.base_rate = base_rate

    def prior(self, snap):
        product = snap.get("product")
        return self.priors.get(product, 0.0) if product else 0.0

    def fit(self, examples, epochs=600, rate=0.3, l2=0.02):
        positives = sum(e["label"] for e in examples)
        self.base_rate = positives / len(examples) if examples else 0.0
        counts = {}
        for e in examples:
            product = e["snapshot"].get("product")
            if product:
                pos, total = counts.get(product, (0, 0))
                counts[product] = (pos + e["label"], total + 1)
        # Lissé vers le taux moyen : 3 exemples fictifs par produit.
        self.priors = {p: (pos + 3 * self.base_rate) / (n + 3) - self.base_rate
                       for p, (pos, n) in counts.items()}
        data = [(features(e["snapshot"], self.prior(e["snapshot"])), e["label"]) for e in examples]
        size = len(data[0][0]) if data else 0
        self.weights = [0.0] * size
        for _ in range(epochs):
            gradient = [0.0] * size
            for x, y in data:
                error = _sigmoid(sum(w * v for w, v in zip(self.weights, x))) - y
                for i, v in enumerate(x):
                    gradient[i] += error * v
            for i in range(size):
                penalty = l2 * self.weights[i] if i else 0.0
                self.weights[i] -= rate * (gradient[i] / len(data) + penalty)
        return self

    def score(self, snap):
        if not self.weights:
            return 0.0
        x = features(snap, self.prior(snap))
        return _sigmoid(sum(w * v for w, v in zip(self.weights, x)))

    def to_dict(self):
        return {"weights": self.weights, "priors": self.priors, "base_rate": self.base_rate}

    @classmethod
    def from_dict(cls, data):
        return cls(data.get("weights"), data.get("priors"), data.get("base_rate", 0.0))


# ------------------------------------------------------------------ banc d'essai

def _day(example):
    return str(example.get("at", ""))[:10]


def daily_hits(examples, rank_fn, k=TOP_K):
    """{journée: opportunités réelles (étiquette 1) parmi les k premières}."""
    days = {}
    for e in examples:
        days.setdefault(_day(e), []).append(e)
    result = {}
    for day, rows in days.items():
        top = sorted(rows, key=lambda e: rank_fn(e["snapshot"]), reverse=True)[:k]
        result[day] = (sum(e["label"] for e in top), len(top))
    return result


def hits_at_k(examples, rank_fn, k=TOP_K):
    """Renvoie (touchés, places évaluées, journées)."""
    per_day = daily_hits(examples, rank_fn, k)
    return (sum(h for h, _ in per_day.values()), sum(n for _, n in per_day.values()),
            len(per_day))


def clearly_better(test, new_fn, old_fn, k=TOP_K):
    """Le nouveau tri doit gagner plus de journées qu'il n'en perd ET avoir une
    avance nette (≥ 2 opportunités et ≥ 10 %). Un écart d'une unité, ou
    obtenu sur une seule journée chanceuse, ne suffit pas."""
    new_days, old_days = daily_hits(test, new_fn, k), daily_hits(test, old_fn, k)
    wins = sum(new_days[d][0] > old_days[d][0] for d in new_days)
    losses = sum(new_days[d][0] < old_days[d][0] for d in new_days)
    new_total = sum(h for h, _ in new_days.values())
    old_total = sum(h for h, _ in old_days.values())
    gain = new_total - old_total
    return wins > losses and gain >= max(2, 0.10 * old_total), wins, losses


def evaluate_and_train(decisions_path=DECISIONS_PATH, purchases_path=PURCHASES_PATH,
                       model_path=MODEL_PATH, profit_min=DEFAULT_PROFIT_MIN, test_share=0.3):
    """Entraîne sur les décisions anciennes, compare sur les récentes, n'active
    le nouveau tri que s'il fait mieux. Renvoie un rapport lisible."""
    examples = labelled_examples(decisions_path, purchases_path, profit_min)
    positives = sum(e["label"] for e in examples)
    report = {
        "date": _now_iso(), "exemples": len(examples), "positifs": positives,
        "motifs": {}, "actif": False, "raison": "",
        "ancien": None, "nouveau": None,
    }
    for e in examples:
        report["motifs"][e["motif"]] = report["motifs"].get(e["motif"], 0) + 1
    if len(examples) < MIN_LABELS or positives < MIN_POSITIVES:
        report["raison"] = (f"Pas assez de décisions pour apprendre sans se tromper : "
                            f"{len(examples)}/{MIN_LABELS} jugées dont {positives}/{MIN_POSITIVES} "
                            f"bonnes pistes ou achats rentables.")
        _save_model(model_path, None, report)
        return report

    cut = max(1, int(len(examples) * (1 - test_share)))
    train, test = examples[:cut], examples[cut:]
    if not test or not any(e["label"] for e in train):
        report["raison"] = "Découpage impossible : pas d'exemple récent ou pas de positif ancien."
        _save_model(model_path, None, report)
        return report
    model = RankingModel().fit(train)
    old = hits_at_k(test, baseline_rank)
    new = hits_at_k(test, model.score)
    report["entrainement"], report["test"] = len(train), len(test)
    report["opportunites_test"] = sum(e["label"] for e in test)
    report["ancien"] = {"touches": old[0], "places": old[1], "journees": old[2]}
    report["nouveau"] = {"touches": new[0], "places": new[1], "journees": new[2]}
    better, wins, losses = clearly_better(test, model.score, baseline_rank)
    report["journees_gagnees"], report["journees_perdues"] = wins, losses
    if better:
        report["actif"] = True
        report["raison"] = (f"Nouveau tri activé : {new[0]} opportunités dans le top {TOP_K} "
                            f"contre {old[0]} pour le tri actuel, sur {len(test)} annonces "
                            f"jamais vues à l'apprentissage ({wins} journées gagnées, "
                            f"{losses} perdues).")
        # Pour l'usage réel, on réentraîne sur toutes les données disponibles.
        model = RankingModel().fit(examples)
    else:
        report["raison"] = (f"Nouveau tri NON activé : {new[0]} opportunités dans le top {TOP_K} "
                            f"contre {old[0]} pour le tri actuel ({wins} journées gagnées, "
                            f"{losses} perdues) — pas d'amélioration nette, le tri actuel est gardé.")
    _save_model(model_path, model if report["actif"] else None, report)
    return report


def _save_model(path, model, report):
    data = {"actif": bool(model), "rapport": report}
    if model:
        data["modele"] = model.to_dict()
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_active_model(path=MODEL_PATH):
    """Le modèle de tri, seulement s'il a été validé par le banc d'essai."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not data.get("actif") or not data.get("modele"):
        return None
    return RankingModel.from_dict(data["modele"])


def load_report(path=MODEL_PATH):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("rapport")
    except (OSError, ValueError):
        return None


if __name__ == "__main__":
    result = evaluate_and_train()
    print(json.dumps(result, ensure_ascii=False, indent=2))

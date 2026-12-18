"""Âge d'une annonce déduit de son numéro.

Depuis fin 2026, le catalogue Vinted n'expose plus la date de publication
(ni ``created_at_ts`` ni l'horodatage de la photo). Les numéros d'annonce sont
en revanche attribués dans l'ordre, à un rythme global à peu près constant :
environ 150 nouvelles annonces par seconde (mesuré sur historique_annonces.jsonl,
de l'annonce 9 843 251 901 du 1er septembre 2026 à l'annonce 11 252 913 752 du
18 décembre 2026).

Chaque lecture « plus récent d'abord » fournit un repère : la plus grande
annonce lue existait à l'heure de la lecture. La « frontière » (numéro le plus
récent sur tout Vinted) se déduit des repères, et l'âge d'une annonce est
l'écart à cette frontière divisé par le rythme. Le rythme se recalibre tout
seul quand les repères couvrent assez de temps.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

DEFAULT_RATE = 150.0          # annonces créées par seconde sur Vinted
MIN_RATE, MAX_RATE = 40.0, 800.0
MAX_POINTS = 300
POINT_RETENTION = 14 * 86400
MIN_CALIBRATION_SPAN = 3 * 3600


class IdClock:
    def __init__(self, path=None, rate=DEFAULT_RATE):
        self.path = Path(path) if path else None
        self.default_rate = float(rate)
        self.points: list[list[float]] = []    # [heure, plus grand numéro lu]
        if self.path:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.points = [[float(t), float(i)] for t, i in data.get("points", [])]
            except (OSError, ValueError, TypeError, AttributeError):
                self.points = []

    def save(self, now=None):
        if not self.path:
            return
        now = float(now if now is not None else time.time())
        self.points = [p for p in self.points if now - p[0] <= POINT_RETENTION][-MAX_POINTS:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"points": self.points, "rate": self.rate()}), encoding="utf-8")
        tmp.replace(self.path)

    def observe(self, item_ids, now=None):
        ids = [int(i) for i in item_ids if str(i).isdigit()]
        if not ids:
            return
        now = float(now if now is not None else time.time())
        self.points.append([now, float(max(ids))])
        if len(self.points) > MAX_POINTS * 2:
            self.points = self.points[-MAX_POINTS:]

    def rate(self):
        """Rythme de création ; recalibré quand l'historique est assez long."""
        if len(self.points) < 2:
            return self.default_rate
        first = min(self.points)
        last = max(self.points)
        span = last[0] - first[0]
        if span < MIN_CALIBRATION_SPAN:
            return self.default_rate
        # Enveloppe haute : le plus grand numéro vu au début et à la fin.
        early = max(i for t, i in self.points if t - first[0] <= 600)
        late = max(i for t, i in self.points if last[0] - t <= 600)
        measured = (late - early) / span
        return min(MAX_RATE, max(MIN_RATE, measured)) if measured > 0 else self.default_rate

    def frontier(self, now=None):
        """Numéro estimé de l'annonce la plus récente de Vinted à ``now``."""
        if not self.points:
            return None
        now = float(now if now is not None else time.time())
        rate = self.rate()
        return max(i + rate * max(0.0, now - t) for t, i in self.points)

    def created_at(self, item_id, now=None):
        """Heure de publication estimée (epoch), ou None sans repère."""
        try:
            number = int(item_id)
        except (TypeError, ValueError):
            return None
        now = float(now if now is not None else time.time())
        frontier = self.frontier(now)
        if frontier is None:
            return None
        age = max(0.0, (frontier - number) / self.rate())
        return now - age

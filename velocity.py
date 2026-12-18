"""Vitesse de vente — uniquement sur ventes CONFIRMÉES.

Une annonce peut disparaître d'une recherche « plus récent d'abord » sans être
vendue : vérifié le 18/12/2026, les 8 « disparitions » relevées par le bot
étaient toujours en vente. Une disparition n'est donc qu'un signal : l'annonce
passe en « statut inconnu » jusqu'à ce que sa page soit lue (item_status.py) :

* vendue    -> compte comme vente ; « éclair » si partie en moins de
               ``fast_minutes`` après sa publication (estimée) ;
* réservée, retirée -> notées, mais jamais comptées comme ventes ;
* en ligne  -> fausse alerte, l'annonce redevient suivie normalement.

Une annonce encore en ligne après ``fast_minutes`` compte comme « lente ».
Par produit :

* ``fast_rate``  : part des annonces suivies vendues en moins de 30 min
                   (lissée tant qu'il y a peu de données) ;
* ``fast_price`` : prix médian de ces ventes éclair ;
* ``sold`` / ``reserved`` / ``removed`` / ``unknown`` : compteurs bruts.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

from item_status import ONLINE, REMOVED, RESERVED, SOLD

SCHEMA = 2               # v1 comptait les disparitions comme ventes : abandonné
PRIOR_RATE = 0.15
PRIOR_WEIGHT = 4
MAX_EVENTS = 400
QUERY_RETENTION_SECONDS = 2 * 86400

# Statuts internes d'une annonce suivie.
ALIVE = "alive"            # en ligne, moins de 30 min
SLOW = "slow"              # toujours en ligne après 30 min
VANISHED = "vanished"      # disparue d'une recherche, statut inconnu
FAST = "fast"              # vente confirmée en moins de 30 min
SOLD_LATE = "sold"         # vente confirmée, délai > 30 min ou inconnu
RESERVED_S = "reserved"
REMOVED_S = "removed"
UNKNOWN_EVENT = "inconnue"


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


class SalesVelocity:
    def __init__(self, path=None, fast_minutes=30, retention_days=21):
        self.path = Path(path) if path else None
        self.fast_seconds = float(fast_minutes) * 60
        self.retention_seconds = float(retention_days) * 86400
        self.items: dict[str, dict] = {}
        self.queries: dict[str, dict] = {}
        self.events: list[dict] = []
        if self.path:
            self._load()
        self._reindex()

    def _reindex(self):
        """Index produit -> annonces : product_stats ne parcourt plus tout."""
        self._by_product: dict[str, set[str]] = {}
        for item_id, item in self.items.items():
            if item.get("product"):
                self._by_product.setdefault(item["product"], set()).add(item_id)

    # ------------------------------------------------------------ stockage
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            return
        self.items = data.get("items") or {}
        self.queries = data.get("queries") or {}
        self.events = data.get("events") or []

    def save(self, now=None):
        if not self.path:
            return
        self.prune(now)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({
            "schema": SCHEMA, "items": self.items,
            "queries": self.queries, "events": self.events[-MAX_EVENTS:],
        }, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def prune(self, now=None):
        now = float(now if now is not None else time.time())
        self.items = {
            key: item for key, item in self.items.items()
            if now - float(item.get("last", 0)) <= self.retention_seconds
        }
        self.queries = {
            key: query for key, query in self.queries.items()
            if now - float(query.get("at", 0)) <= QUERY_RETENTION_SECONDS
        }
        self.events = [
            event for event in self.events
            if now - float(event.get("at", 0)) <= self.retention_seconds
        ][-MAX_EVENTS:]
        self._reindex()

    # --------------------------------------------------------- observation
    def observe(self, query_key, rows, now=None):
        """Enregistre une lecture « plus récent d'abord » et renvoie les
        annonces qui en ont disparu depuis la lecture précédente (statut
        inconnu : à confirmer avec ``confirm``).

        ``rows`` : dicts ``id``, ``price``, ``title`` et, si connu,
        ``created`` (epoch secondes), dans l'ordre affiché par Vinted.
        """
        now = float(now if now is not None else time.time())
        # Première lecture de cette recherche : les annonces déjà en ligne
        # ont un âge inconnu, elles ne pourront jamais compter comme « éclair ».
        first_look = query_key not in self.queries
        ids = []
        for row in rows:
            item_id = str(row.get("id") or "")
            if not item_id or item_id in ids:
                continue
            ids.append(item_id)
            item = self.items.get(item_id)
            if item is None:
                item = self.items[item_id] = {
                    "first": now, "status": ALIVE, "product": "",
                }
                if first_look:
                    item["birth_unknown"] = True
            item["last"] = now
            created = _num(row.get("created"))
            if created and created <= now:
                item["created"] = created
                item.pop("birth_unknown", None)
            price = _num(row.get("price"))
            if price:
                item["price"] = price
            if row.get("title"):
                item["title"] = str(row["title"])[:120]
            if item["status"] == VANISHED:
                # Revue dans une recherche : la disparition était fausse.
                self._set_event_status(item_id, ONLINE, now)
                item["status"] = ALIVE
                item.pop("gone_at", None)
            if (item["status"] == ALIVE
                    and now - self._birth(item) > self.fast_seconds):
                item["status"] = SLOW          # toujours là après 30 min

        previous = self.queries.get(query_key, {}).get("ids", [])
        present = set(ids)
        vanished = []
        for index, item_id in enumerate(previous):
            if item_id in present:
                continue
            # Disparue alors qu'une annonce plus ancienne est encore affichée.
            if any(older in present for older in previous[index + 1:]):
                event = self._vanish(item_id, now)
                if event:
                    vanished.append(event)
        self.queries[query_key] = {"ids": ids, "at": now}
        return vanished

    def _birth(self, item):
        return float(item.get("created") or item.get("first") or 0)

    def _vanish(self, item_id, now):
        item = self.items.get(item_id)
        if item is None or item.get("status") not in (ALIVE, SLOW):
            return None
        item["was_slow"] = item["status"] == SLOW
        item["status"] = VANISHED
        item["gone_at"] = now
        event = {
            "id": item_id, "at": now, "product": item.get("product", ""),
            "price": item.get("price"), "title": item.get("title", ""),
            "minutes": round(max(0.0, now - self._birth(item)) / 60, 1),
            "status": UNKNOWN_EVENT, "fast": False,
        }
        self.events.append(event)
        return event

    def _set_event_status(self, item_id, status, now, fast=False):
        for event in reversed(self.events):
            if event["id"] == str(item_id):
                event["status"] = status
                event["fast"] = fast
                event["checked_at"] = now
                return

    # --------------------------------------------------------- confirmation
    def pending_checks(self, limit=6):
        """Annonces disparues à vérifier, produits reconnus d'abord, puis les
        plus récentes (ce sont elles qui peuvent être des ventes éclair)."""
        pending = [
            (item_id, item) for item_id, item in self.items.items()
            if item.get("status") == VANISHED
        ]
        pending.sort(key=lambda pair: (
            not pair[1].get("product"), -float(pair[1].get("gone_at", 0)),
        ))
        return [item_id for item_id, _ in pending[:max(0, int(limit))]]

    def confirm(self, item_id, status, now=None):
        """Applique le statut lu sur la page de l'annonce (item_status.py)."""
        item = self.items.get(str(item_id))
        if item is None or status is None:
            return None
        now = float(now if now is not None else time.time())
        if status == ONLINE:
            item["status"] = SLOW if item.get("was_slow") else ALIVE
            item.pop("gone_at", None)
            self._set_event_status(item_id, ONLINE, now)
            return ONLINE
        if status == SOLD:
            # La vente a eu lieu au plus tard quand l'annonce a disparu.
            sold_by = float(item.get("gone_at", now))
            fast = (not item.get("birth_unknown") and not item.get("was_slow")
                    and sold_by - self._birth(item) <= self.fast_seconds)
            item["status"] = FAST if fast else SOLD_LATE
            self._set_event_status(item_id, SOLD, now, fast=fast)
            return SOLD
        item["status"] = RESERVED_S if status == RESERVED else REMOVED_S
        self._set_event_status(item_id, status, now)
        return status

    # ------------------------------------------------------------ étiquettes
    def needs_product(self, item_id):
        """Vrai si l'annonce est suivie mais pas encore rattachée à un produit."""
        item = self.items.get(str(item_id))
        return item is not None and not item.get("product") and not item.get("unknown")

    def mark_unknown(self, item_id):
        """Annonce examinée sans produit reconnu : inutile de recommencer."""
        item = self.items.get(str(item_id))
        if item is not None:
            item["unknown"] = True

    def tag(self, item_id, product):
        """Associe une annonce observée au produit reconnu par le bot."""
        item = self.items.get(str(item_id))
        if item is not None and product:
            previous = item.get("product")
            if previous and previous != product:
                self._by_product.get(previous, set()).discard(str(item_id))
            item["product"] = str(product)
            self._by_product.setdefault(str(product), set()).add(str(item_id))
            for event in reversed(self.events):
                if event["id"] == str(item_id):
                    event["product"] = str(product)
                    break

    # ---------------------------------------------------------- statistiques
    def product_stats(self, product):
        counts = {FAST: 0, SOLD_LATE: 0, SLOW: 0, RESERVED_S: 0, REMOVED_S: 0, VANISHED: 0}
        fast_prices, sold_minutes = [], []
        if not self._by_product.get(product):
            return None
        for item_id in self._by_product.get(product, ()):
            item = self.items.get(item_id)
            if item is None or item.get("product") != product:
                continue
            status = item.get("status")
            if status in counts:
                counts[status] += 1
            if status == FAST and item.get("price"):
                fast_prices.append(float(item["price"]))
            if status in (FAST, SOLD_LATE) and not item.get("birth_unknown"):
                sold_minutes.append((float(item["gone_at"]) - self._birth(item)) / 60)
        fast = counts[FAST]
        # Échantillon : annonces dont on SAIT si elles sont parties en 30 min.
        samples = fast + counts[SLOW] + counts[SOLD_LATE]
        return {
            "product": product,
            "samples": samples,
            "fast": fast,
            "sold": fast + counts[SOLD_LATE],
            "reserved": counts[RESERVED_S],
            "removed": counts[REMOVED_S],
            "unknown": counts[VANISHED],
            "fast_rate": round(
                (fast + PRIOR_RATE * PRIOR_WEIGHT) / (samples + PRIOR_WEIGHT), 3),
            "raw_fast_rate": round(fast / samples, 3) if samples else 0.0,
            "fast_price": round(statistics.median(fast_prices), 2) if fast_prices else None,
            "median_minutes": round(statistics.median(sold_minutes), 1) if sold_minutes else None,
        }

    def summary(self, limit=30, min_samples=1):
        rows = [self.product_stats(p) for p in self._by_product if p]
        rows = [row for row in rows if row and row["samples"] >= min_samples]
        rows.sort(key=lambda row: (row["fast_rate"], row["samples"]), reverse=True)
        return rows[:limit]

    def recent_events(self, limit=30, fast_only=False):
        events = [e for e in self.events if e.get("fast") or not fast_only]
        return list(reversed(events[-limit:]))


def describe_speed(stats, fast_minutes=30):
    """Phrase courte pour les alertes, sur ventes confirmées uniquement."""
    if not stats or stats.get("samples", 0) < 2:
        return ""
    text = f"{stats['fast']}/{stats['samples']} vendus en < {fast_minutes:g} min (confirmé)"
    if stats.get("fast_price"):
        text += f", vers {stats['fast_price']:.0f} €"
    return text

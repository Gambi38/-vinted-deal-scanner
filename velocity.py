"""Vitesse de vente : quels produits partent en moins de 30 minutes ?

Vinted ne publie pas l'historique des ventes, mais le catalogue « plus récent
d'abord » le trahit : si une annonce disparaît alors qu'une annonce PLUS
ANCIENNE qu'elle est toujours affichée, elle n'a pas été poussée vers la page
suivante, elle a été retirée du catalogue (vendue, réservée ou supprimée).

Le module compare chaque lecture d'une recherche à la précédente, estime la
durée de vie des annonces disparues et calcule, par produit :

* ``fast_rate``  : part des annonces vendues en moins de ``fast_minutes`` ;
* ``fast_price`` : prix médian de ces ventes éclair (le prix qui part vite) ;
* ``median_minutes`` : durée de vie médiane des annonces disparues.

Une annonce encore en ligne après ``fast_minutes`` compte comme « lente » :
le taux reflète donc toutes les annonces vues, pas seulement les vendues.
Tout est pur et testable sans réseau ; l'état tient dans un petit JSON.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

SCHEMA = 1
PRIOR_RATE = 0.15        # taux supposé tant qu'on a peu d'observations
PRIOR_WEIGHT = 4         # poids de cette hypothèse (en nombre d'annonces)
MAX_EVENTS = 400
QUERY_RETENTION_SECONDS = 2 * 86400

ALIVE, FAST, SLOW, GONE = "alive", "fast", "slow", "gone"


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
        annonces détectées comme disparues depuis la lecture précédente.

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
        if item is None or item.get("status") in (FAST, GONE):
            return None
        birth = self._birth(item)
        lower = max(0.0, float(item.get("last", now)) - birth)
        upper = max(0.0, now - birth)
        if upper <= self.fast_seconds and not item.get("birth_unknown"):
            item["status"] = FAST
        elif lower > self.fast_seconds:
            item["status"] = SLOW
        else:
            item["status"] = GONE              # fenêtre trop large pour trancher
        item["gone_at"] = now
        event = {
            "id": item_id, "at": now, "product": item.get("product", ""),
            "price": item.get("price"), "title": item.get("title", ""),
            "minutes": round((lower + upper) / 2 / 60, 1),
            "fast": item["status"] == FAST,
        }
        self.events.append(event)
        return event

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
        fast_prices, lifetimes = [], []
        fast = slow = 0
        for item_id in self._by_product.get(product, ()):
            item = self.items.get(item_id)
            if item is None or item.get("product") != product:
                continue
            status = item.get("status")
            if status == FAST:
                fast += 1
                if item.get("price"):
                    fast_prices.append(float(item["price"]))
            elif status == SLOW:
                slow += 1
            if "gone_at" in item:
                lifetimes.append((float(item["gone_at"]) - self._birth(item)) / 60)
        samples = fast + slow
        if not samples:
            return None
        return {
            "product": product,
            "samples": samples,
            "fast": fast,
            "fast_rate": round(
                (fast + PRIOR_RATE * PRIOR_WEIGHT) / (samples + PRIOR_WEIGHT), 3),
            "raw_fast_rate": round(fast / samples, 3),
            "fast_price": round(statistics.median(fast_prices), 2) if fast_prices else None,
            "median_minutes": round(statistics.median(lifetimes), 1) if lifetimes else None,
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
    """Phrase courte pour les alertes : « 4/5 vendus en < 30 min »."""
    if not stats or stats.get("samples", 0) < 2:
        return ""
    text = f"{stats['fast']}/{stats['samples']} partis en < {fast_minutes:g} min"
    if stats.get("fast_price"):
        text += f" (vers {stats['fast_price']:.0f} €)"
    return text

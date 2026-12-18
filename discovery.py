"""Radar « Découverte » : repérer une bonne affaire HORS de la liste connue.

Pour un produit que le bot ne connaît pas, il n'existe pas de prix de revente
fiable. Le radar compare donc l'annonce à des annonces SEMBLABLES déjà lues
(mêmes mots distinctifs dans le titre) et repère un écart inhabituel :

* au moins ``min_comparables`` annonces semblables (6 par défaut) ;
* prix ≤ ``max_ratio`` × médiane des semblables (55 %) ;
* écart d'au moins ``min_gap`` euros (15 €) et anomalie robuste (écart
  à la médiane > 2 × la dispersion médiane absolue).

Le résultat est une « Découverte » avec ses preuves (nombre de semblables,
médiane, exemples). Ce n'est JAMAIS une « Affaire validée » : il n'y a ni
prix de revente vérifié ni historique de ventes pour ce produit.

L'exploration (``ExplorationPlanner``) réserve à chaque passage quelques
recherches hors liste, en priorité celles que le radar connaît le moins.
"""
from __future__ import annotations

import json
import re
import statistics
import time
import unicodedata
from pathlib import Path

DECOUVERTE = "DECOUVERTE"

STOPWORDS = frozenset("""
a au aux avec de des du en et la le les pour sur un une ou par plus tres tout
the and for with of to in on new neuf neuve occasion bon bonne etat tbe parfait
parfaite comme excellent comprise compris inclus incluse lot vend vends vente
met voor van de het een en zonder nieuw goede staat zgan nog als
""".split())
# Titres qui ne sont pas le produit lui-même : écart de prix normal, pas une affaire.
NOT_THE_PRODUCT = (
    "boite vide", "boite seule", "sans console", "pour pieces", "pour piece", "hs",
    "en panne", "casse", "cassee", "defectueux", "kapot", "defect", "ne fonctionne pas",
    "coque", "housse", "etui", "pochette", "chargeur", "cable", "notice seule",
    "manette seule", "skin", "sticker", "support", "verre trempe", "protection",
    "lege doos", "alleen doos", "voor onderdelen", "faux", "replique", "copie",
)
MIN_PLAUSIBLE_RATIO = 0.15
MAX_ENTRIES = 20000
RETENTION_SECONDS = 14 * 86400


def plain(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("'", " ").replace("’", " ")
    return " ".join(re.findall(r"[a-z0-9]+", text))


def informative_tokens(title) -> frozenset[str]:
    """Mots qui décrivent le produit : marques, modèles, références."""
    def keep(token):
        if token in STOPWORDS:
            return False
        if token.isdigit():
            return len(token) >= 3                     # « 128 » Go, « 2024 »…
        return len(token) >= 2
    return frozenset(token for token in plain(title).split() if keep(token))


def listing_kind(title) -> str:
    from listing_analysis import comparable_group
    return comparable_group(title).split("|", 1)[1]


def not_the_product(title) -> bool:
    text = f" {plain(title)} "
    return any(f" {plain(term)} " in text for term in NOT_THE_PRODUCT)


class ComparableIndex:
    def __init__(self, path=None, min_comparables=6, max_ratio=0.55, min_gap=15.0,
                 min_similarity=0.5):
        self.path = Path(path) if path else None
        self.min_comparables = int(min_comparables)
        self.max_ratio = float(max_ratio)
        self.min_gap = float(min_gap)
        self.min_similarity = float(min_similarity)
        self.entries: dict[str, dict] = {}
        self._index: dict[str, set[str]] = {}
        if self.path:
            self._load()

    # ------------------------------------------------------------ stockage
    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for item_id, entry in (data.get("entries") or {}).items():
            if isinstance(entry, dict) and entry.get("tokens") and entry.get("price"):
                self._put(item_id, entry)

    def save(self, now=None):
        if not self.path:
            return
        now = float(now if now is not None else time.time())
        keep = sorted(
            (e for e in self.entries.items() if now - e[1].get("at", 0) <= RETENTION_SECONDS),
            key=lambda pair: pair[1].get("at", 0),
        )[-MAX_ENTRIES:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"entries": dict(keep)}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def _put(self, item_id, entry):
        old = self.entries.get(item_id)
        if old:
            for token in old["tokens"]:
                self._index.get(token, set()).discard(item_id)
        self.entries[item_id] = entry
        for token in entry["tokens"]:
            self._index.setdefault(token, set()).add(item_id)

    def __len__(self):
        return len(self.entries)

    # ------------------------------------------------------------ données
    def add(self, item_id, title, price, query="", now=None):
        """Ajoute une annonce lue (seules les annonces du produit lui-même)."""
        try:
            price = float(price)
        except (TypeError, ValueError):
            return
        tokens = informative_tokens(title)
        if price <= 0 or len(tokens) < 2 or not_the_product(title):
            return
        self._put(str(item_id), {
            "tokens": sorted(tokens), "price": round(price, 2),
            "title": str(title)[:90], "query": plain(query),
            "groupe": listing_kind(title),
            "at": float(now if now is not None else time.time()),
        })

    def comparables(self, item_id, title, limit=40):
        """Annonces semblables : similarité de Jaccard sur les mots distinctifs."""
        tokens = informative_tokens(title)
        if len(tokens) < 2:
            return []
        # Seulement le même type d'annonce : complet, console seule, lot…
        group = listing_kind(title)
        counts: dict[str, int] = {}
        for token in tokens:
            for other in self._index.get(token, ()):
                if other != str(item_id):
                    counts[other] = counts.get(other, 0) + 1
        scored = []
        for other, shared in counts.items():
            if shared < 2 or self.entries[other].get("groupe", group) != group:
                continue
            other_tokens = set(self.entries[other]["tokens"])
            similarity = shared / len(tokens | other_tokens)
            # Les mots qui décrivent CETTE annonce doivent se retrouver chez le
            # semblable (« gears war » absent d'une « Xbox One S » : pas comparable),
            # et le semblable ne doit pas décrire un tout autre produit.
            covers_item = shared / len(tokens) >= 0.75
            covers_other = shared / len(other_tokens) >= 0.6
            if similarity >= self.min_similarity and covers_item and covers_other:
                scored.append((similarity, other))
        scored.sort(reverse=True)
        return [(sim, self.entries[other]) for sim, other in scored[:limit]]

    def known_level(self, query) -> int:
        """Nombre d'annonces déjà apprises pour une recherche d'exploration."""
        key = plain(query)
        return sum(1 for entry in self.entries.values() if entry.get("query") == key)

    # ------------------------------------------------------------ radar
    def evaluate(self, item_id, title, price):
        """Renvoie une Découverte (dict avec preuves) ou None."""
        try:
            price = float(price)
        except (TypeError, ValueError):
            return None
        if price <= 0 or not_the_product(title):
            return None
        similar = self.comparables(item_id, title)
        if len(similar) < self.min_comparables:
            return None
        prices = [entry["price"] for _, entry in similar]
        median = statistics.median(prices)
        mad = statistics.median(abs(p - median) for p in prices)
        ratio = price / median if median else 1.0
        gap = median - price
        robust_low = mad == 0 or gap > 2 * mad
        if ratio > self.max_ratio or gap < self.min_gap or not robust_low:
            return None
        if ratio < MIN_PLAUSIBLE_RATIO:
            # −85 % ou plus : bien plus souvent un autre produit (jeu seul vs
            # console) qu'une affaire. Pas une Découverte sans autre preuve.
            return None
        return {
            "statut": DECOUVERTE,
            "comparables": len(similar),
            "mediane": round(median, 2),
            "ratio": round(ratio, 3),
            "ecart": round(gap, 2),
            "dispersion": round(mad, 2),
            "exemples": [
                {"titre": entry["title"], "prix": entry["price"]}
                for _, entry in similar[:3]
            ],
        }


class ExplorationPlanner:
    """Choisit les recherches hors liste du passage : les moins connues d'abord,
    puis celles explorées il y a le plus longtemps."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.state: dict[str, float] = {}
        if self.path:
            try:
                self.state = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.state = {}

    def pick(self, queries, count, index=None):
        queries = [q for q in dict.fromkeys(str(q).strip() for q in queries) if q]
        if count <= 0 or not queries:
            return []
        known = {q: (index.known_level(q) if index is not None else 0) for q in queries}
        ranked = sorted(queries, key=lambda q: (known[q] >= 200, self.state.get(plain(q), 0)))
        return ranked[:count]

    def mark(self, query, now=None):
        self.state[plain(query)] = float(now if now is not None else time.time())

    def save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.state), encoding="utf-8")


def describe(found) -> str:
    return (f"{found['comparables']} annonces semblables, médiane {found['mediane']:.0f} €, "
            f"celle-ci à {found['ratio'] * 100:.0f} % (−{found['ecart']:.0f} €)")

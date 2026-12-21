"""Revente prudente calculée sur les VRAIS prix Vinted, produit par produit.

Mesuré le 21/12/2026 sur les annonces lues par le bot : pour 25 des 44 produits
les plus vus, la revente du catalogue dépassait de plus de 15 % la médiane des
prix demandés sur Vinted (Switch 2 : 400 € au catalogue, 250 € sur Vinted).
Le bot voyait donc des « affaires » qui n'en étaient pas. À l'inverse, certains
produits étaient sous-estimés (Switch OLED : 155 € au catalogue, 200 € sur
Vinted), et de vraies affaires étaient rejetées.

Le bot étiquette déjà chaque annonce lue avec son produit (velocity.py). Ici :

* on garde les prix des 14 derniers jours pour ce produit ;
* on écarte les prix aberrants par rapport au catalogue (< 30 % : accessoire
  ou pièce mal étiqueté ; > 250 % : lot ou erreur) ;
* avec au moins ``min_samples`` prix (8), revente prudente =
  médiane × ``prudence`` (0,90) — les prix demandés sont au-dessus des prix
  réellement payés ;
* sinon, la revente du catalogue est gardée telle quelle.
"""
from __future__ import annotations

import statistics
import time

MIN_SAMPLES = 8
PRUDENCE = 0.90
WINDOW_SECONDS = 14 * 86400
LOW_CUT, HIGH_CUT = 0.30, 2.50


class MarketReference:
    def __init__(self, items, min_samples=MIN_SAMPLES, prudence=PRUDENCE, now=None):
        """``items`` : annonces suivies par velocity.py (id -> dict avec
        ``product``, ``price``, ``last``)."""
        self.min_samples = int(min_samples)
        self.prudence = float(prudence)
        now = float(now if now is not None else time.time())
        self.prices: dict[str, list[float]] = {}
        for item in (items or {}).values():
            product, price = item.get("product"), item.get("price")
            if not product or not price or now - float(item.get("last", now)) > WINDOW_SECONDS:
                continue
            self.prices.setdefault(product, []).append(float(price))

    def reference(self, product, catalog_resale=None):
        """Renvoie un dict (médiane, échantillon, revente prudente) ou None."""
        prices = list(self.prices.get(product) or ())
        if catalog_resale:
            low, high = LOW_CUT * float(catalog_resale), HIGH_CUT * float(catalog_resale)
            prices = [p for p in prices if low <= p <= high]
        if len(prices) < self.min_samples:
            return None
        median = statistics.median(prices)
        return {
            "mediane": round(median, 2),
            "annonces": len(prices),
            "revente_prudente": round(median * self.prudence, 2),
        }

    def adjust_rule(self, rule):
        """Copie de la règle avec la revente du marché (si assez de données).
        La règle d'origine n'est jamais modifiée."""
        product = rule.get("label") or rule.get("model")
        catalog_resale = rule.get("resale_low")
        ref = self.reference(product, catalog_resale)
        if ref is None:
            return rule, None
        resale = ref["revente_prudente"]
        ratio = (float(rule.get("resale_high") or catalog_resale or resale)
                 / float(catalog_resale or resale or 1))
        adjusted = dict(rule)
        adjusted["resale_low"] = resale
        adjusted["resale_high"] = round(resale * max(1.0, ratio), 2)
        adjusted["market_avg"] = ref["mediane"]
        adjusted["catalog_resale_low"] = catalog_resale
        adjusted["external_source"] = (
            f"marché Vinted : médiane {ref['mediane']:.0f} € sur {ref['annonces']} annonces")
        # Le plafond de recherche suit la nouvelle revente.
        return adjusted, ref

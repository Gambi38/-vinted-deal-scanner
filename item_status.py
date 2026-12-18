"""Statut réel d'une annonce, lu sur sa page (vérifié le 18/12/2026).

* vendue   : ``is_closed`` vrai et ``can_buy`` faux (page 200)
* réservée : ``is_reserved`` vrai
* retirée  : page 404/410, ou ``is_hidden`` vrai
* en ligne : ``can_buy`` vrai, ni fermée ni réservée — la disparition
  dans la recherche était une fausse alerte

Les drapeaux figurent dans les données Next.js de la page, échappées
(``\\"is_closed\\":true``). Rien n'est déduit quand ils sont absents.
"""
from __future__ import annotations

import re

SOLD, RESERVED, REMOVED, ONLINE = "vendue", "reservee", "retiree", "en_ligne"
STATUSES = (SOLD, RESERVED, REMOVED, ONLINE)


def _flag(html, name):
    match = re.search(r'\\?"' + re.escape(name) + r'\\?"\s*:\s*(true|false)', html or "")
    return None if match is None else match.group(1) == "true"


def parse_item_status(html, http_status=200):
    """Renvoie un statut de STATUSES, ou None si la page ne permet pas de conclure."""
    if http_status in (404, 410):
        return REMOVED
    if http_status != 200:
        return None
    closed = _flag(html, "is_closed")
    reserved = _flag(html, "is_reserved")
    hidden = _flag(html, "is_hidden")
    can_buy = _flag(html, "can_buy")
    if closed:
        return SOLD
    if reserved:
        return RESERVED
    if hidden:
        return REMOVED
    if closed is False and can_buy:
        return ONLINE
    return None


def item_url(item_id, base_url="https://www.vinted.be"):
    digits = "".join(ch for ch in str(item_id) if ch.isdigit())
    return f"{base_url.rstrip('/')}/items/{digits}"

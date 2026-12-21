"""Lecture complète d'une page d'annonce Vinted (structure relevée le 18/12/2026).

Le catalogue ne donne que le titre et le prix. La page de l'annonce contient
en plus, dans un bloc JSON-LD standard (``<script type="application/ld+json">``) :
nom, description complète, marque, photo, prix, état et disponibilité ; et
dans les données Next.js : l'état affiché (« Neuf sans étiquette »…),
« Ajouté il y a … », les photos, la catégorie, la note du vendeur.
"""
from __future__ import annotations

import html as html_lib
import json
import re

from item_status import parse_item_status

LD_RE = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S)
CONDITIONS = {
    "NewCondition": "Neuf", "UsedCondition": "Occasion",
    "RefurbishedCondition": "Reconditionné", "DamagedCondition": "Endommagé",
}


def _unescape_flight(value):
    """Les données Next.js sont échappées une fois (\\" et \\n)."""
    try:
        return json.loads(f'"{value}"')
    except ValueError:
        return value


def _flight_value(page, pattern):
    match = re.search(pattern, page)
    return _unescape_flight(match.group(1)) if match else None


RELATIVE_RE = re.compile(
    r"(?:il y a|vor|geleden|ago|hace|fa)?\s*(une?|\d+)\s*"
    r"(minute|min|heure|uur|hour|stunde|hora|ora|jour|dag|day|tag|día|dia|giorn|semaine|week|woche|semana|settiman|mois|maand|month|monat|mes|mes)",
    re.I)
UNIT_HOURS = {"minute": 1 / 60, "min": 1 / 60, "heure": 1, "uur": 1, "hour": 1, "stunde": 1,
              "hora": 1, "ora": 1, "jour": 24, "dag": 24, "day": 24, "tag": 24, "día": 24,
              "dia": 24, "giorn": 24, "semaine": 168, "week": 168, "woche": 168,
              "semana": 168, "settiman": 168, "mois": 720, "maand": 720, "month": 720,
              "monat": 720, "mes": 720}


def relative_age_hours(text):
    """« Il y a 11 heures » -> 11.0 (borne basse : l'annonce a au moins cet âge).
    « à l'instant » / « just now » -> 0. None si illisible."""
    value = str(text or "").strip().lower()
    if not value:
        return None
    if any(word in value for word in ("instant", "just now", "zojuist", "gerade")):
        return 0.0
    match = RELATIVE_RE.search(value)
    if not match:
        return None
    count = 1 if match.group(1).lower() in ("un", "une") else int(match.group(1))
    return float(count) * UNIT_HOURS[match.group(2).lower()]


def parse_item_page(page, http_status=200):
    """Renvoie un dict ; champs absents = None (jamais inventés)."""
    details = {
        "statut": parse_item_status(page, http_status), "titre": None, "description": None,
        "marque": None, "prix": None, "etat": None, "etat_schema": None,
        "ajoute": None, "photos": [], "nb_photos": 0, "categorie_id": None,
        "note_vendeur": None, "disponible": None, "age_heures": None, "plateforme": None,
    }
    if http_status != 200 or not page:
        return details
    for raw in LD_RE.findall(page):
        try:
            data = json.loads(html_lib.unescape(raw))
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "Product":
            continue
        details["titre"] = data.get("name")
        details["description"] = data.get("description")
        brand = data.get("brand")
        details["marque"] = brand.get("name") if isinstance(brand, dict) else brand
        image = data.get("image")
        if isinstance(image, str):
            details["photos"] = [image]
        elif isinstance(image, list):
            details["photos"] = [i for i in image if isinstance(i, str)]
        offers = data.get("offers") or {}
        if isinstance(offers, dict):
            try:
                details["prix"] = float(offers.get("price"))
            except (TypeError, ValueError):
                pass
            condition = str(offers.get("itemCondition", "")).rsplit("/", 1)[-1]
            details["etat_schema"] = CONDITIONS.get(condition)
            details["disponible"] = "InStock" in str(offers.get("availability", ""))
        break
    details["etat"] = _flight_value(
        page, r'\\"title\\":\\"État\\",\\"value\\":\\"((?:[^"\\]|\\\\.)*?)\\"')
    details["ajoute"] = _flight_value(
        page, r'\\"code\\":\\"upload_date\\",\\"data\\":\{\\"title\\":\\"[^"\\]*\\",\\"value\\":\\"((?:[^"\\]|\\\\.)*?)\\"')
    category = re.search(r'\\"catalog_id\\":\\"?(\d+)', page)
    details["categorie_id"] = int(category.group(1)) if category else None
    reputation = re.search(r'\\"feedback_reputation\\":([0-9.]+)', page)
    if reputation:
        details["note_vendeur"] = round(float(reputation.group(1)) * 5, 2)
    photo_ids = set(re.findall(r'\\"id\\":\\"(\d\d_[0-9a-z]{5}_[A-Za-z0-9]+)\\"', page))
    details["nb_photos"] = len(photo_ids) or len(details["photos"])
    if details["description"] is None:
        details["description"] = _flight_value(
            page, r'\\"data\\":\{\\"description\\":\\"((?:[^"\\]|\\\\.)*?)\\"')
    details["age_heures"] = relative_age_hours(details["ajoute"])
    # Jeux vidéo : la plateforme choisie par le vendeur (relevé le 21/12/2026).
    platform = re.search(
        r'data-testid="item-attributes-video_game_platform-link"[^>]*>([^<]+)<', page)
    if platform is None:
        platform = re.search(
            r'\\"code\\":\\"video_game_platform\\".*?\\"value\\":\\"((?:[^"\\]|\\\\.)*?)\\"', page)
    details["plateforme"] = html_lib.unescape(platform.group(1)).strip() if platform else None
    return details

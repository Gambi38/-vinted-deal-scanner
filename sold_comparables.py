"""Read-only estimates from explicit, user-confirmed sold observations.

This module never queries a marketplace. A separate local database input is
required; asking for an estimate without observations creates no file.
"""
from __future__ import annotations

import re
import sqlite3
from statistics import median
import unicodedata
from collections.abc import Mapping
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


DATABASE_NAME = "ventes-confirmees.sqlite3"
IDENTITY_FIELDS = ("model", "platform", "capacity", "condition", "bundle")
DEFAULT_MIN_SAMPLES = 5
DEFAULT_WINDOW_DAYS = 90
MAX_WINDOW_DAYS = 365
UNKNOWN = frozenset({"", "-", "?", "unknown", "inconnu", "inconnue", "all", "any",
                     "tous", "non précisé", "non précisée", "unspecified", "non renseigne"})
CAPACITY_RE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(go|gb|to|tb|mo|mb)$")
TRACKING_PARAMETERS = frozenset({"fbclid", "gclid", "_trkparms", "_trksid", "mkcid",
                                 "mkrid", "campid", "customid", "toolid"})
SCHEMA = """
CREATE TABLE IF NOT EXISTS sold_observations (
    id INTEGER PRIMARY KEY,
    model TEXT NOT NULL, platform TEXT NOT NULL, capacity TEXT NOT NULL,
    condition TEXT NOT NULL, bundle TEXT NOT NULL,
    marketplace TEXT NOT NULL, country TEXT NOT NULL, sold_at TEXT NOT NULL,
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    source TEXT NOT NULL, reference TEXT NOT NULL, listed_at TEXT,
    reference_key TEXT NOT NULL, recorded_at TEXT NOT NULL,
    UNIQUE (marketplace, country, reference_key)
);
CREATE INDEX IF NOT EXISTS sold_by_identity ON sold_observations (
    model, platform, capacity, condition, bundle, marketplace, country, sold_at
);
"""


def _text(value, label, max_length=160):
    if not isinstance(value, str):
        raise ValueError(f"{label} requis.")
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    if not value or len(value) > max_length or any(ord(char) < 32 for char in value):
        raise ValueError(f"{label} invalide.")
    return value


def _identity(identity):
    if not isinstance(identity, Mapping):
        raise ValueError("Identité du produit requise.")
    out = {}
    for key in IDENTITY_FIELDS:
        value = _text(identity.get(key), key).casefold()
        if value in UNKNOWN:
            raise ValueError(f"{key} doit être précisé (n/a uniquement si non applicable).")
        if value in {"n/a", "non applicable", "sans objet", "not applicable"}:
            if key in {"model", "condition", "bundle"}:
                raise ValueError(f"{key} ne peut pas être n/a ; indiquez le produit, son état ou son contenu.")
            value = "n/a"
        if key == "capacity":
            size = CAPACITY_RE.fullmatch(value)
            if size:
                unit = {"go": "gb", "to": "tb", "mo": "mb"}.get(size[2], size[2])
                num = format(Decimal(size[1].replace(",", ".")).normalize(), "f")
                value = f"{num} {unit}"
        out[key] = value
    return out


def _market(marketplace, country):
    name = _text(marketplace, "marketplace", 50).casefold()
    code = _text(country, "country", 2).upper()
    if name in UNKNOWN or not re.fullmatch(r"[A-Z]{2}", code):
        raise ValueError("Marketplace et code pays à deux lettres requis (ex. BE).")
    return name, code


def _cents(value, label, *, positive=False):
    if isinstance(value, bool):
        raise ValueError(f"{label} doit être un montant en euros.")
    try:
        euro = Decimal(str(value).strip().replace(",", "."))
        if not euro.is_finite() or euro < 0 or euro > 1_000_000 or (positive and euro <= 0):
            raise ValueError(f"{label} invalide.")
        cents = euro * 100
        if cents != cents.to_integral_value():
            raise ValueError(f"{label} ne peut pas dépasser deux décimales.")
        return int(cents)
    except (InvalidOperation, TypeError) as error:
        raise ValueError(f"{label} doit être un montant en euros.") from error


def _when(value, label):
    try:
        if isinstance(value, datetime):
            timestamp = value
        elif isinstance(value, date):
            timestamp = datetime.combine(value, time.min, timezone.utc)
        else:
            text = _text(value, label, 40)
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
                timestamp = datetime.combine(date.fromisoformat(text), time.min, timezone.utc)
            else:
                timestamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if timestamp.utcoffset() is None:
            raise ValueError
        return timestamp.astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError(f"{label} doit être une date ISO ou un horodatage ISO avec fuseau.") from error


def _stamp(timestamp):
    return timestamp.isoformat(timespec="microseconds")


def _reference_key(reference):
    if "://" not in reference:
        return "ref:" + reference.casefold()
    try:
        parts = urlsplit(reference)
        host = (parts.hostname or "").casefold().removeprefix("www.")
        if (parts.scheme.casefold() not in {"https", "http"} or not host
                or parts.username is not None or parts.password is not None):
            raise ValueError
        # Vinted and eBay append optional title slugs to immutable listing IDs.
        patterns = ((r"(?:^|\.)vinted\.[a-z.]+$", r"^/items/(\d+)(?:[-/]|$)"),
                    (r"(?:^|\.)ebay\.[a-z.]+$", r"^/itm/(?:[^/]+/)?(\d+)(?:/|$)"))
        for host_pattern, item_pattern in patterns:
            if re.search(host_pattern, host):
                hit = re.search(item_pattern, parts.path)
                if hit:
                    return f"url:{host}:{hit[1]}"
        query = urlencode(sorted(
            (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not key.casefold().startswith("utm_") and key.casefold() not in TRACKING_PARAMETERS
        ))
        return "url:" + urlunsplit(("", host, parts.path.rstrip("/"), query, "")).lstrip("/")
    except ValueError as error:
        raise ValueError("Référence de vente invalide.") from error


def _db_path(data_dir):
    return Path(data_dir).expanduser() / DATABASE_NAME


def _public_row(row):
    public = dict(row)
    public["price_eur"] = public.pop("price_cents") / 100
    public.pop("reference_key", None)
    public.update(currency="EUR", confirmed_sold=True)
    return public


def add_observation(data_dir, observation, *, now=None):
    """Append one confirmed sale. Duplicates are retained once, never updated."""
    if not isinstance(observation, Mapping) or observation.get("confirmed_sold") is not True:
        raise ValueError("Confirmez que cette observation correspond à une vente conclue.")
    if str(observation.get("currency", "")).upper() != "EUR":
        raise ValueError("Devise EUR requise ; pas de conversion automatique.")
    at = _when(now, "now") if now is not None else datetime.now(timezone.utc)
    sold_at = _when(observation.get("sold_at"), "sold_at")
    if sold_at > at:
        raise ValueError("La vente ne peut pas être datée dans le futur.")
    listed_at = observation.get("listed_at")
    if listed_at not in (None, ""):
        listed_at = _when(listed_at, "date de mise en vente")
        if listed_at > sold_at:
            raise ValueError("La mise en vente doit précéder ou coïncider avec la vente.")
    else:
        listed_at = None
    item = _identity(observation)
    marketplace, country = _market(observation.get("marketplace"), observation.get("country"))
    reference = _text(observation.get("reference"), "référence", 500)
    item.update(
        marketplace=marketplace, country=country, sold_at=_stamp(sold_at),
        price_cents=_cents(observation.get("price_eur"), "prix de vente", positive=True),
        source=_text(observation.get("source"), "source", 100), reference=reference,
        reference_key=_reference_key(reference), recorded_at=_stamp(at),
        listed_at=_stamp(listed_at) if listed_at is not None else None,
    )
    if item["source"].casefold() in UNKNOWN:
        raise ValueError("Une source identifiable est requise.")
    path = _db_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(SCHEMA)
        with db:
            if "listed_at" not in {row["name"] for row in db.execute("PRAGMA table_info(sold_observations)")}:
                db.execute("ALTER TABLE sold_observations ADD COLUMN listed_at TEXT")
            cols = ", ".join(item)
            values = ", ".join(":" + key for key in item)
            cursor = db.execute(
                f"INSERT INTO sold_observations ({cols}) VALUES ({values}) "
                "ON CONFLICT(marketplace, country, reference_key) DO NOTHING", item)
            added = cursor.rowcount == 1
            row = db.execute(
                "SELECT * FROM sold_observations WHERE marketplace=:marketplace AND "
                "country=:country AND reference_key=:reference_key", item).fetchone()
            # Important if the same ID was entered twice with incompatible facts.
            # Do not silently overwrite the previous verified record.
            fields = (*IDENTITY_FIELDS, "sold_at", "price_cents")
            conflict = not added and (any(row[key] != item[key] for key in fields)
                                       or bool(row["listed_at"] and item["listed_at"] and
                                               row["listed_at"] != item["listed_at"]))
            if not added and not conflict and not row["listed_at"] and item["listed_at"]:
                db.execute("UPDATE sold_observations SET listed_at=? WHERE id=?", (item["listed_at"], row["id"]))
                row = db.execute("SELECT * FROM sold_observations WHERE id=?", (row["id"],)).fetchone()
            return {"added": added, "conflict": conflict, "observation": _public_row(row)}


def estimate_resale(data_dir, identity, marketplace, country, *,
                    costs_eur=0, desired_margin_eur=100,
                    window_days=DEFAULT_WINDOW_DAYS,
                    min_samples=DEFAULT_MIN_SAMPLES, now=None):
    """Estimate lower-quartile proceeds and the corresponding safe buy ceiling."""
    if type(window_days) is not int or not 1 <= window_days <= MAX_WINDOW_DAYS:
        raise ValueError(f"window_days doit être compris entre 1 et {MAX_WINDOW_DAYS}.")
    if type(min_samples) is not int or not DEFAULT_MIN_SAMPLES <= min_samples <= 100:
        raise ValueError(f"min_samples doit être compris entre {DEFAULT_MIN_SAMPLES} et 100.")
    at = _when(now, "now") if now is not None else datetime.now(timezone.utc)
    item = _identity(identity)
    marketplace, country = _market(marketplace, country)
    costs = _cents(costs_eur, "frais")
    target = _cents(desired_margin_eur, "marge souhaitée")
    start = _stamp(at - timedelta(days=window_days))
    match = dict(item, marketplace=marketplace, country=country, start=start, end=_stamp(at))
    path = _db_path(data_dir)
    prices = []
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            where = " AND ".join(f"{key}=:{key}" for key in (*IDENTITY_FIELDS, "marketplace", "country"))
            prices = [row[0] for row in db.execute(
                f"SELECT price_cents FROM sold_observations WHERE {where} "
                "AND sold_at >= :start AND sold_at <= :end ORDER BY price_cents", match)]
    count = len(prices)
    # Nearest-rank 25th percentile, no interpolation or rounding upward.
    resale = prices[(count - 1) // 4] if count >= min_samples else None
    ceiling = max(0, resale - costs - target) if resale is not None else None
    return {
        "identity": item, "marketplace": marketplace, "country": country,
        "sample_count": count, "min_samples": min_samples, "window_days": window_days,
        "window_start": start, "as_of": _stamp(at), "currency": "EUR",
        "status": "estimate" if resale is not None else "insufficient_data",
        "quantile": 0.25, "quantile_method": "nearest_rank",
        "conservative_resale_eur": resale / 100 if resale is not None else None,
        "usual_sold_price_eur": round(median(prices) / 100, 2) if resale is not None else None,
        "costs_eur": costs / 100, "desired_margin_eur": target / 100,
        "max_purchase_eur": ceiling / 100 if ceiling is not None else None,
    }


def confirmed_working_sales(data_dir, identity, marketplace, country, *, now=None):
    """Read recent, exact, user-documented working sales without creating a database."""
    at = _when(now, "now") if now is not None else datetime.now(timezone.utc)
    item = _identity(identity)
    if item["condition"] != "working":
        raise ValueError("Compare uniquement des appareils fonctionnels après réparation.")
    marketplace, country = _market(marketplace, country)
    start = _stamp(at - timedelta(days=DEFAULT_WINDOW_DAYS))
    match = dict(item, marketplace=marketplace, country=country, start=start, end=_stamp(at))
    path = _db_path(data_dir)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        listed_col = ("listed_at" if "listed_at" in {row["name"] for row in
                      db.execute("PRAGMA table_info(sold_observations)")} else "NULL AS listed_at")
        where = " AND ".join(f"{key}=:{key}" for key in (*IDENTITY_FIELDS, "marketplace", "country"))
        rows = list(db.execute(f"SELECT reference, reference_key, price_cents, sold_at, {listed_col} "
                    f"FROM sold_observations WHERE {where} AND sold_at >= :start AND sold_at <= :end "
                    "ORDER BY sold_at DESC, id DESC", match))
    return [{
        "exact_model": item["model"], "price": row["price_cents"] / 100, "verified": True,
        "status": "sold", "evidence": row["reference"], "sale_id": row["reference_key"],
        "days_to_sell": (_when(row["sold_at"], "vente") - _when(row["listed_at"], "publication")
                         ).total_seconds() / 86400 if row["listed_at"] else None,
    } for row in rows]

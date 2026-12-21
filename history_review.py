"""Read-only correction of legacy alert labels before ranking or display.

The old files are deliberately never rewritten. We only quarantine entries
whose stored valuation is unsupported by the visible identity; we don't
invent a valuation for the corrected platform or bundle.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping


PLATFORMS = (
    ("WIIU", r"wii[\s-]*u"),
    ("SWITCH2", r"(?:nintendo\s+)?switch[\s-]*2"),
    ("SWITCH", r"(?:nintendo\s+)?switch"),
    ("WII", r"(?:nintendo\s+)?wii"),
    ("PS5", r"(?:playstation\s*5|ps\s*5)"),
    ("PS4", r"(?:playstation\s*4|ps\s*4)"),
    ("PS3", r"(?:playstation\s*3|ps\s*3)"),
    ("XBOX", r"(?:xbox\s*(?:one|series|360)|xbox)"),
    ("3DS", r"(?:nintendo\s+)?3ds"),
    ("DS", r"(?:nintendo\s+)?ds(?:\s+lite)?"),
    ("GAMECUBE", r"(?:nintendo\s+)?gamecube"),
)
PLATFORM_PATTERNS = tuple(
    (name, re.compile(r"(?<!\w)(?:" + pattern + r")(?!\w)"))
    for name, pattern in PLATFORMS
)
PLATFORM_LABELS = {
    "WIIU": "Wii U", "WII": "Wii", "SWITCH2": "Nintendo Switch 2",
    "SWITCH": "Nintendo Switch", "PS5": "PS5", "PS4": "PS4",
    "PS3": "PS3", "XBOX": "Xbox", "3DS": "Nintendo 3DS",
    "DS": "Nintendo DS", "GAMECUBE": "GameCube",
}
CATEGORY_PLATFORMS = {f"JEU_{x}": x for x in PLATFORM_LABELS} | {
    "JEU_WII_U": "WIIU", "JEU_SWITCH_2": "SWITCH2", "JEU_XBOX_ONE": "XBOX",
    "JEU_XBOX_SERIES": "XBOX",
}
GAME_NOUN = r"(?:jeux?|games?|juegos?|jogos?|giochi?|spiele?|spellen?|spelletjes?)"
GAME_RE = re.compile(r"\b" + GAME_NOUN + r"\b")
GAME_COUNT = re.compile(r"(?<![\d.,])(\d{1,2})(?:\s*[-x×]\s*|\s+)" + GAME_NOUN + r"\b")
LOT_RE = re.compile(r"\b(?:lot|lote|bundle|partij|pack de|set of|paket)\b")
COMPARISON_FIELDS = (
    "margin", "margin_low", "margin_high", "roi", "roi_low", "resale",
    "resale_low", "resale_high", "score", "opportunity_score", "valeur",
    "max_offer", "target_price", "learned", "delai", "delai_jours",
    "fast_rate", "fast_samples", "fast_price", "fast_sale_rate", "fast_sale_samples",
    "fast_sale_price", "solidite", "demand_score", "reference_source", "sales_volume",
    "match_confidence", "catalog_description",
)


def _plain(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).lower()
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def platforms_in(value: object) -> set[str]:
    """Return explicit distinct generations; Wii U is not also Wii."""
    remaining = _plain(value)
    found = set()
    for name, pattern in PLATFORM_PATTERNS:
        remaining, count = pattern.subn(" ", remaining)
        if count:
            found.add(name)
    return found


def _counted_games(text: str) -> set[int]:
    return {int(count) for count in GAME_COUNT.findall(text)}


def _classify(row: Mapping) -> dict | None:
    title = _plain(row.get("title"))
    model = _plain(row.get("product") or row.get("model"))
    category = str(row.get("category") or "").strip().upper()
    product_type = str(row.get("type") or row.get("product_type") or "").strip().upper()
    if not title:
        return None
    observed = platforms_in(title)
    target = CATEGORY_PLATFORMS.get(category)
    model_platforms = platforms_in(model)
    if not target and len(model_platforms) == 1 and product_type in {"GAME", "CONSOLE", ""}:
        target = next(iter(model_platforms))

    def issue(code, text):
        return {
            "code": code, "reason": text,
            "expected_platform": PLATFORM_LABELS.get(target),
            "observed_platforms": [PLATFORM_LABELS[p] for p in sorted(observed)],
        }

    if target and observed and target not in observed:
        explicit_platforms = ", ".join(PLATFORM_LABELS[p] for p in sorted(observed))
        return issue("platform_mismatch",
                     f"Le titre indique {explicit_platforms}, pas {PLATFORM_LABELS[target]}.")
    if target and target in observed and observed - {target} and product_type != "ACCESSORY":
        return issue("platform_mixed", "Le titre mentionne plusieurs plateformes : vérifier le contenu.")

    # Only game lots. Do not touch ordinary "console + 2 jeux" or rules whose
    # context doesn't establish which product is being valued.
    model_is_lot = bool(LOT_RE.search(model))
    model_count = _counted_games(model) if model_is_lot else set()
    title_is_game_lot = bool(LOT_RE.search(title) and GAME_RE.search(title))
    is_game = product_type == "GAME" or category in CATEGORY_PLATFORMS
    if not (is_game and (model_is_lot or title_is_game_lot)):
        return None
    if not observed:
        return issue("lot_platform_unverified", "Lot de jeux sans plateforme confirmée dans le titre.")
    if len(observed) > 1:
        return issue("platform_mixed", "Lot de jeux sur plusieurs plateformes : vérifier le contenu.")
    if title_is_game_lot and not model_is_lot:
        return issue("lot_single_valuation", "Le titre décrit un lot, pas le jeu à l'unité utilisé pour la marge.")
    count = _counted_games(title)
    if (len(count) != 1 or next(iter(count)) < max(model_count, default=2)):
        return issue("lot_quantity_unverified", "Le nombre de jeux annoncé pour ce lot n'est pas confirmé.")
    return None


def reclassify_legacy_row(row: Mapping) -> dict:
    """Copy a stored row. Keep price and evidence but clear unsupported values."""
    out = dict(row)
    review = _classify(row)
    if review is None:
        return out
    out.update(
        history_review=review, statut="A_VERIFIER", zone="A_VERIFIER",
        price_zone="A_VERIFIER", reason=review["reason"], risk=review["reason"],
    )
    for field in COMPARISON_FIELDS:
        if field in out:
            out[field] = None
    # Stored analyses can retain the original product as evidence, but can't
    # be reused as a confirmed identity for this display.
    if isinstance(out.get("analysis"), Mapping):
        analysed = dict(out["analysis"])
        analysed["produit"] = {"valeur": None, "preuves": []}
        analysed["solidite"] = None
        out["analysis"] = analysed
    return out


def partition_legacy_rows(rows: Iterable[Mapping]) -> tuple[list[dict], list[dict]]:
    """Stable partition for summary counts and manual review display."""
    rankable, quarantined = [], []
    for row in rows:
        classified = reclassify_legacy_row(row)
        (quarantined if classified.get("history_review") else rankable).append(classified)
    return rankable, quarantined

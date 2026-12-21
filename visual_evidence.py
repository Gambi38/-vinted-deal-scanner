"""Attach visual evidence without inventing a model or a repair diagnosis."""
import json
import re
import unicodedata


def _family(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    rules = (
        (r"\b(?:wii\s*u)\b", "wii-u"),
        (r"\bwii\b", "wii"),
        (r"\bswitch\s*2\b", "switch-2"),
        (r"\bswitch\b", "switch"),
        (r"\b(?:ps\s*5|play\s*station\s*5)\b", "ps5"),
        (r"\b(?:ps\s*4|play\s*station\s*4)\b", "ps4"),
        (r"\bxbox\s+series\s+([xs])\b", None),
        (r"\b(?:nintendo\s+)?3ds\b", "3ds"),
        (r"\b(?:nintendo\s+)?2ds\b", "2ds"),
    )
    for regex, label in rules:
        match = re.search(regex, text)
        if match:
            return label or f"xbox-series-{match.group(1)}"
    return None


def attach_visual_evidence(row):
    """Persist OCR hints; reserve contradictory listings for manual review."""
    status = row.get("photo_ocr_status")
    if not status:
        return False
    raw_models = row.get("photo_ocr_models")
    models = list(dict.fromkeys(x[:64] for x in raw_models if isinstance(x,str) and x.strip()))[:5] if isinstance(raw_models,(list,tuple)) else []
    try:
        analysis = json.loads(row.get("analyse") or "{}")
    except (ValueError,TypeError):
        analysis = {}
    if not isinstance(analysis,dict):
        analysis = {}
    analysis["photo"] = {"status": status, "models": models}
    row["analyse"] = json.dumps(analysis, ensure_ascii=False)

    product_type = str(row.get("product_type") or row.get("_product_type") or "").upper()
    if status != "ok" or product_type not in {"CONSOLE", "GAME", "JEU"} or re.search(r"\b(?:lot|bundle|pack)\b", str(row.get("title","")), re.I):
        return False
    expected = _family(row.get("model"))
    found = {_family(x) for x in models} - {None}
    if not expected or len(found) != 1 or expected in found:
        return False
    reason = "La référence lisible sur la photo ne correspond pas au modèle estimé"
    row["statut"] = "A_VERIFIER"
    row["_lead"] = True
    row["risk"] = "; ".join(filter(None,[row.get("risk"),reason]))
    row["doutes"] = " | ".join(filter(None,[row.get("doutes"),reason]))
    for key in ("margin_low","roi_low","resale_low","max_offer","opportunity_score","valeur"):
        row[key] = None
    row["price_zone"] = ""
    return True


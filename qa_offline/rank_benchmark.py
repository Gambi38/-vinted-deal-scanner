"""Offline evaluation of two frozen ranks against human observations."""
import argparse
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import io
import json
from pathlib import Path
import re

FIELDS = ("observed_at", "listing_id", "availability", "exact_id",
          "margin_eur", "old_score", "new_score")


def template_csv():
    return ",".join(FIELDS) + "\n"


def _time(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("observed_at / cutoff must include UTC offset")
    return dt.astimezone(timezone.utc)


def _number(value):
    try:
        # Belgian Excel often uses a semicolon separator and decimal commas.
        n = Decimal(str(value).replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError("invalid number") from exc
    if not n.is_finite():
        raise ValueError("number must be finite")
    return n


def _read(text, margin_min):
    text = text.lstrip("\ufeff")
    if len(text) > 2_000_000:
        raise ValueError("CSV too large (maximum 2 MB of text)")
    header = text.splitlines()[0] if text else ""
    delimiter = ";" if header.count(";") > header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    if reader.fieldnames is None or sorted(reader.fieldnames) != sorted(FIELDS):
        raise ValueError("CSV header must contain exactly: " + ", ".join(FIELDS))
    batches = {}
    seen = set()
    for row in reader:
        try:
            if None in row or None in row.values():
                raise ValueError("missing or extra fields")
            row = {k: v.strip() for k, v in row.items()}
            key = row["listing_id"]
            if not re.fullmatch(r"[1-9][0-9]{0,29}", key):
                raise ValueError("listing_id must be the exact numeric ID")
            if key in seen:
                raise ValueError("duplicate listing_id; use first observation only")
            seen.add(key)
            dt = _time(row["observed_at"])
            availability = row["availability"].lower()
            exact = row["exact_id"].lower()
            if availability not in {"available", "unavailable", "unknown"}:
                raise ValueError("availability: available / unavailable / unknown")
            if exact not in {"yes", "no", "unknown"}:
                raise ValueError("exact_id: yes / no / unknown")
            margin = _number(row["margin_eur"]) if row["margin_eur"] else None
            if availability == "unavailable":
                relevant = False
            elif availability == "unknown":
                relevant = None
            elif exact == "no":
                relevant = False
            elif exact == "yes" and margin is not None:
                relevant = margin >= margin_min
            else:
                relevant = None
            batches.setdefault(dt, []).append(
                (key, relevant, _number(row["old_score"]), _number(row["new_score"])))
        except ValueError as exc:
            raise ValueError(f"CSV line {reader.line_num}: {exc}") from exc
    return batches


def _metrics(batches, score_col, known_relevant, publish):
    top = [r for batch in batches
           for r in sorted(sorted(batch, key=lambda row: int(row[0])),
                           key=lambda row: row[score_col], reverse=True)[:10]]
    positives = sum(row[1] is True for row in top)
    known = sum(row[1] is not None for row in top)
    return {
        "precision_at_10_known": positives / known if publish and known else None,
        "recall_at_10_known": positives / known_relevant if publish and known_relevant else None,
        "top10_size": len(top), "top10_known": known, "top10_unknown": len(top) - known,
        "top10_relevant": positives if publish else None,
    }


def evaluate_csv(text, *, cutoff=None, margin_min=100, synthetic=False):
    """Use <cutoff for development and >=cutoff for holdout, never scoring development rows."""
    threshold = _number(margin_min)
    if threshold < 0:
        raise ValueError("margin_min must be nonnegative")
    try:
        batches = _read(text, threshold)
    except csv.Error as exc:
        raise ValueError(f"invalid CSV: {exc}") from exc
    times = sorted(batches)
    if cutoff not in (None, ""):
        split_at = _time(cutoff)
    elif len(times) >= 2:
        split_at = times[min(len(times) - 1, max(1, len(times) * 7 // 10))]
    else:
        split_at = times[0] if times else None
    holdout = [batches[dt] for dt in times if dt >= split_at] if split_at else []
    development = [batches[dt] for dt in times if dt < split_at] if split_at else []
    known = sum(row[1] is not None for batch in holdout for row in batch)
    relevant = sum(row[1] is True for batch in holdout for row in batch)
    total = sum(map(len, holdout))
    sufficient = bool(development) and known >= 50
    status = "insufficient_data"
    if sufficient:
        status = "synthetic_only" if synthetic else "descriptive_only"
    return {
        "status": status, "synthetic": bool(synthetic),
        "cutoff_utc": split_at.isoformat() if split_at else None,
        "margin_min_eur": str(threshold),
        "development_batches": len(development), "development_rows": sum(map(len, development)),
        "holdout_batches": len(holdout), "holdout_rows": total, "holdout_known": known,
        "holdout_unknown": total - known, "holdout_relevant": relevant if sufficient else None,
        "min_known_holdout": 50,
        "old": _metrics(holdout, 2, relevant, sufficient),
        "new": _metrics(holdout, 3, relevant, sufficient),
        "scope": "human labels in supplied snapshots only, not realized resale profit or proof of a winning rank",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", nargs="?", type=Path)
    parser.add_argument("--template", action="store_true", help="print empty CSV header")
    parser.add_argument("--cutoff", help="holdout start in ISO 8601 with timezone")
    parser.add_argument("--margin-min", default="100")
    parser.add_argument("--synthetic", action="store_true")
    args = parser.parse_args()
    if args.template:
        print(template_csv(), end="")
        return
    if args.csv_path is None:
        parser.error("provide CSV path or use --template")
    try:
        result = evaluate_csv(args.csv_path.read_text(encoding="utf-8-sig"), cutoff=args.cutoff,
                              margin_min=args.margin_min, synthetic=args.synthetic)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()


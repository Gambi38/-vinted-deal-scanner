"""Manual repair triage. No URLs are fetched, and observations remain unverified."""
from contextlib import closing
from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit, urlunsplit

import repair_mode as rm
import repair_investigation as ri

FILENAME = "reparations_manuelles.sqlite3"
HOSTS = {"vinted.be", "www.vinted.be", "vinted.fr", "www.vinted.fr", "vinted.nl", "www.vinted.nl",
         "2ememain.be", "www.2ememain.be", "2dehands.be", "www.2dehands.be",
         "ebay.be", "www.ebay.be", "ebay.fr", "www.ebay.fr",
         "facebook.com", "www.facebook.com", "m.facebook.com"}
MAX_BATCH = 30
FACEBOOK_HOSTS = frozenset({"facebook.com", "www.facebook.com", "m.facebook.com"})
MINIMUM_PRICE = re.compile(r"\b(?:offre minimale?|offre minimum|prix minimum|minimum offer|minimum bid|minimumbod)\b", re.I)
MINIMUM_PRICE_LINE = re.compile(r"^\s*(?:offre minimale?|offre minimum|prix minimum|minimum offer|minimum bid|minimumbod)\s*[:=]?\s*(\d+(?:[,.]\d{1,2})?)\s*(?:€|eur)?\s*$", re.I)

RESALE_WORKING = ri._words(
    r"fonctionne (?:bien|correctement|parfaitement|sans (?:probleme|souci))|tout fonctionne|fonctionne$|"
    r"parfait etat de fonctionnement|en etat de marche|(?:100 )?fonctionnel(?:le)?|"
    r"(?:test[eé] et )?werkt (?:goed|prima|perfect|naar behoren)|"
    r"volledig werkend|getest en werkend|(?:fully|tested and) working|works (?:well|fine|perfectly)|works$|werkt$"
)
RESALE_DUBIOUS = ri._words(
    r"fonctionne sauf|werkt behalve|works except|en panne|intermittent(?:e)?|pas fonctionnel(?:le)?|niet werkend|"
    r"defaut de fonctionnement|probleme de fonctionnement|"
    r"seulement (?:test[eé]|essay[eé])|geen idee of|"
    r"(?:lot|bundle|pakket|partij) (?:de|d|of|van)|lots? mixtes?|mixed lot"
)
NON_SALE_HEADING = re.compile(
    r"^(?:(?:annonce|offre) (?:de |d )?)?(?:"
    r"(?:je |nous |on )?(?:rachete|rachetons|achete|achetons|cherche|cherchons|recherche|recherchons)(?: |$)|"
    r"(?:rachat|recherche|achat recherche|wanted|looking for|buying|gezocht|ik zoek|wij zoeken)(?: |$)|"
    r"(?:service(?:s)? (?:de |d )?(?:reparation|depannage|installation|transport|remorquage)|"
    r"repair service|reparatieservice|reparatie aangeboden|transport service|transportdienst|"
    r"repare (?:votre|vos)|location (?:de|d)|te huur|for rent|a louer|abonnement|compte (?:xbox|psn|nintendo))(?: |$))"
)
SERVICE_OR_WANTED_ONLY = ri._words(
    r"(?:uniquement|seulement|only|enkel|alleen) (?:le |la |un |une |a |the |de |een )?"
    r"(?:service|depannage|transport|remorquage|reparation)|"
    r"(?:appareil|materiel|console|device|toestel) (?:n est )?(?:pas vendu|non vendu|not for sale)"
)
RESALE_MODEL_HINT = re.compile(r"\b[a-z]{1,5}[- ]?[0-9]{2,6}[a-z0-9]{0,8}\b")
RESALE_SPEC_HINT = re.compile(r"(?:\b(?:720|1080|1440|2160|4320)p\b|\b[0-9]+(?:go|gb|to|tb|hz|kg|w|v|mah)\b|\b(?:19|20)[0-9]{2}\b)")


def _working_resale(title, description, catalog):
    """Classify a seller-declared working whole device; never assign a valuation."""
    title_n = ri._plain(title)
    clauses = list(ri._clauses(title, description))
    if (rm.PART_ONLY.search(rm.plain(title)) or ri.PART_HEAD.search(title_n)
        or ri.COMPATIBILITY.search(title_n) or ri.LOT.search(title_n)
        or re.match(r"^(?:lot|bundle|partij|pakket)\b", title_n)
        or any(ri._part_is_the_offer(norm)
               for _, _, norm in clauses)):
        raise ValueError("L'achat-revente exige un appareil complet, pas un accessoire, un lot douteux ou un service.")
    if ri.investigate_repair(title, description) or any(
        ri._hit(ri.UNTESTED, norm) or ri._hit(RESALE_DUBIOUS, norm) or ri._hit(ri.MISSING_ACCESSORY, norm)
        or re.search(r"\bne fonctionne (?:pas|plus|qu|que)\b|\bnon fonctionnel(?:le)?\b", norm)
        for _, _, norm in clauses
    ):
        raise ValueError("Fonctionnement douteux ou panne déclarée : cette annonce ne relève pas de l'achat-revente fonctionnel.")
    model, _ = rm.match_model(rm.plain(title), catalog["modeles"])
    family = next((name for name, cue in ri.FAMILIES if cue.search(title_n)), None)
    identity_text = RESALE_SPEC_HINT.sub(" ", title_n)
    if not model and not (family and RESALE_MODEL_HINT.search(identity_text)):
        raise ValueError("Indique la référence identifiable de l'appareil complet dans le titre.")
    if not any(ri._hit(RESALE_WORKING, norm) for _, _, norm in clauses):
        raise ValueError("Le vendeur doit déclarer explicitement que l'appareil fonctionne.")
    return {
        "intent": "resale",
        "modele": (model or {}).get("nom", "Référence à confirmer"),
        "famille": (model or {}).get("famille", family or ""),
        "verification": "Vérifier le fonctionnement, la référence exacte et les ventes conclues comparables.",
        "pannes": [],
        "manque": ["Fonctionnement déclaré par le vendeur, non vérifié.", "Prix de revente non estimé : ventes conclues du même modèle à vérifier."],
        "revente": None,
        "pieces": None,
    }


def candidate(payload, catalog, *, strict=False, mode="repair"):
    if mode not in ("repair", "resale"):
        raise ValueError("Mode inconnu : repair ou resale.")
    strict = strict or mode == "resale"
    if not isinstance(payload, Mapping):
        raise ValueError("Format invalide")
    if strict and (not isinstance(payload.get("title"), str)
                   or payload.get("description") is not None and not isinstance(payload["description"], str)):
        raise ValueError("Le titre et la description doivent être du texte.")
    title = " ".join(str(payload.get("title") or "").split()).strip()
    description = " ".join(str(payload.get("description") or "").split()).strip()
    if not 3 <= len(title) <= 180 or len(description) > 1600:
        raise ValueError("Indique un titre de 3 à 180 caractères (description : 1 600 maximum).")
    if strict and (NON_SALE_HEADING.search(ri._plain(title)) or any(
        SERVICE_OR_WANTED_ONLY.search(norm) for _, _, norm in ri._clauses("", description)
    )):
        raise ValueError("Le lot accepte les appareils en vente, pas les recherches ni les services seuls.")
    entered_price = str(payload.get("price") or "").strip()
    price_line = MINIMUM_PRICE_LINE.fullmatch(entered_price)
    price_type_input = payload.get("price_type", payload.get("price_kind", ""))
    price_type = "minimum" if (
        str(price_type_input).strip().lower() in {"minimum", "min"}
        or price_line or MINIMUM_PRICE.search(title + " " + description)
    ) else "asking"
    try:
        shown = Decimal((price_line[1] if price_line else entered_price).replace(",", "."))
    except InvalidOperation:
        raise ValueError("Prix invalide.") from None
    if not shown.is_finite() or not Decimal("0.01") <= shown <= Decimal("10000"):
        raise ValueError("Prix invalide.")
    price = float(shown.quantize(Decimal("0.01")))
    link = str(payload.get("url") or payload.get("link") or "").strip()
    link_key = None
    if link:
        try:
            u = urlsplit(link)
            if (len(link) > 550 or re.search(r"[\x00-\x20\x7f\\]", link) or u.scheme != "https" or u.hostname not in HOSTS or u.port is not None
                    or u.username or u.password or not u.path or u.path == "/"):
                raise ValueError()
        except ValueError:
            raise ValueError("Utilise un lien HTTPS d’annonce Vinted, 2ememain, 2dehands, eBay ou Facebook Marketplace.") from None
        host = u.hostname.removeprefix("www.")
        if host.startswith("vinted."):
            hit = re.fullmatch(r"/items/(\d+)(?:-[^/]+)?/?", u.path)
            if hit:
                link_key = "vinted:" + hit[1]
                link = f"https://www.{host}/items/{hit[1]}"
        elif host in {"2ememain.be", "2dehands.be"}:
            hit = re.search(r"/m(\d+)(?:-[^/]+)?/?$", u.path) if u.path.startswith("/v/") else None
            if hit:
                link_key = "2ememain:" + hit[1]
                link = urlunsplit(("https", u.hostname, u.path, "", ""))
        elif u.hostname in FACEBOOK_HOSTS:
            hit = re.fullmatch(r"/marketplace/item/([1-9][0-9]{0,29})/?", u.path)
            if hit:
                link_key = "facebook:" + hit[1]
                link = f"https://www.facebook.com/marketplace/item/{hit[1]}/"
        else:
            hit = re.fullmatch(r"/itm/(?:[^/]+/)?(\d+)/?", u.path)
            if hit:
                link_key = "ebay:" + hit[1]
                link = f"https://www.{host}/itm/{hit[1]}"
        if not link_key:
            raise ValueError("Le lien doit pointer vers une annonce précise, pas vers une recherche ou une page d’aide.")
    if strict and not link_key:
        raise ValueError("Lien direct d’annonce obligatoire.")
    if strict and shown > min(Decimal("300"), Decimal(str(catalog["regles"]["achat_max"]))):
        raise ValueError("Prix au-dessus du budget achat.")
    version = (_working_resale(title, description, catalog) if mode == "resale"
               else rm.evaluate(title, price, catalog, extra_text=description))
    if strict and version is None:
        raise ValueError("Aucune panne plausible sur un appareil complet identifié.")
    matched, _ = rm.match_model(rm.plain(title), catalog["modeles"])
    reason = (
        "Prix au-dessus du budget achat" if price > float(catalog["regles"]["achat_max"])
        else "Modèle reconnu, panne non confirmée" if matched else "Modèle ou variante non identifiés"
    )
    if version is None:
        version = {"modele": (matched or {}).get("nom", "Modèle non confirmé"),
                   "famille":(matched or {}).get("famille",""),
                   "verification":(matched or {}).get("verification",""),
                   "pannes":[], "manque":[reason], "plafond":None, "marge":None}
    result = dict(version)
    result["statut"] = rm.A_VERIFIER
    result["manque"] = list(dict.fromkeys([*(result.get("manque") or []), "Saisie manuelle : annonce et état non vérifiés"]))
    if price_type == "minimum":
        result["manque"].append("Offre minimale : le prix de vente final n’est pas confirmé.")
    result["marge"], result["plafond"] = None, None
    result.update(id="manual-"+hashlib.sha256((link_key or f"{rm.plain(title)}|{price}").encode()).hexdigest()[:20],
                  title=title, description=description, prix=price, price_type=price_type, url=link, manuel=True,
                  time=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return result

def batch_candidate(payload, catalog, *, mode=None):
    """Validate pasted entries only; return indexed candidates/errors without writes."""
    entries = payload.get("items") if isinstance(payload, Mapping) else payload
    if mode is None:
        mode = payload.get("mode", "repair") if isinstance(payload, Mapping) else "repair"
    if mode not in ("repair", "resale"):
        raise ValueError("Mode inconnu : repair ou resale.")
    if not isinstance(entries, list):
        raise ValueError("Le lot doit contenir une liste d’annonces.")
    if not 1 <= len(entries) <= MAX_BATCH:
        raise ValueError(f"Indique 1 à {MAX_BATCH} annonces par lot.")
    result = {"received": len(entries), "accepted": [], "errors": []}
    seen = set()
    for index, entry in enumerate(entries):
        try:
            row = candidate(entry, catalog, strict=True, mode=mode)
            if row["id"] in seen:
                raise ValueError("Annonce déjà présente dans ce lot.")
        except ValueError as exc:
            result["errors"].append({"index": index, "error": str(exc)})
        else:
            seen.add(row["id"])
            result["accepted"].append({"index": index, "candidate": row})
    return result


def store(path, row):
    with closing(sqlite3.connect(Path(path)/FILENAME,timeout=5)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS intake (id TEXT PRIMARY KEY, updated TEXT NOT NULL, payload TEXT NOT NULL)")
        conn.execute("INSERT INTO intake VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated,payload=excluded.payload",
                     (row["id"],row["time"],json.dumps(row,ensure_ascii=False)))

def store_many(data_dir, candidate_rows):
    """Atomically add new manual rows only; do not overwrite existing evidence."""
    values = [
        (row["id"], row["time"], json.dumps(row, ensure_ascii=False))
        for row in candidate_rows
    ]
    if not values:
        return 0
    with closing(sqlite3.connect(Path(data_dir) / FILENAME, timeout=5)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS intake (id TEXT PRIMARY KEY, updated TEXT NOT NULL, payload TEXT NOT NULL)")
        cur = conn.executemany(
            "INSERT INTO intake VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING", values
        )
        return cur.rowcount


def saved(path, limit=200):
    db=Path(path)/FILENAME
    if not db.is_file():
        return []
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as conn:
        return [r[0] for r in conn.execute("SELECT payload FROM intake ORDER BY updated DESC LIMIT ?", (int(limit),))]


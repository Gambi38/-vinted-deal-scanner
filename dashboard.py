"""MBK Scanner — interface locale : flux d'affaires, scalp d'un article, vitesse de vente.

Lancement :
    python dashboard.py            # ouvre http://127.0.0.1:8765 dans le navigateur
    python dashboard.py --port 9000 --no-browser

Le serveur n'écoute que sur 127.0.0.1. Il lance les scripts existants
(vinted_api_light.py, watch_finder.py, cheapest_finder.py) comme processus
séparés et lit leurs fichiers de résultats dans runtime_data/.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hmac
import ipaddress
import itertools
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import webbrowser
from collections import deque
from datetime import datetime
from pathlib import Path

from aiohttp import web

from velocity import SalesVelocity
from history_review import reclassify_legacy_row

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("VINTED_DATA_DIR", str(ROOT / "runtime_data"))).expanduser()
UI_PATH = ROOT / "ui" / "index.html"
HISTORY_PATH = ROOT / "historique_annonces.jsonl"
CONFIG_PATH = ROOT / "config.json"
RESULT_MARKER = "@@RESULT@@"
MAX_LOG_LINES = 800
BLOCKED_RETRY_SECONDS = 3600     # après un refus HTTP 403 de Vinted
BLOCKED_MAX_SECONDS = 6 * 3600   # attente maximale entre deux essais bloqués


# ------------------------------------------------------------------ lecture

_FILE_CACHE: dict = {}


def cached_by_mtime(name, paths, build):
    """Ne relit les fichiers que s'ils ont changé (l'interface interroge
    le serveur toutes les 4 s ; le fichier de vitesse peut peser plusieurs Mo)."""
    signature = []
    for path in paths:
        try:
            stat = path.stat()
            signature.append((str(path), stat.st_mtime_ns, stat.st_size))
        except OSError:
            signature.append((str(path), None, None))
    signature = tuple(signature)
    cached = _FILE_CACHE.get(name)
    if cached and cached[0] == signature:
        return cached[1]
    value = build()
    _FILE_CACHE[name] = (signature, value)
    return value


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_alerts(limit=150):
    """Alertes du scanner général (alertes.csv), plus récentes d'abord."""
    path = DATA_DIR / "alertes.csv"
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except (OSError, csv.Error):
        return []
    alerts = []
    for row in rows[-limit:]:
        alerts.append({
            "source": "scanner",
            "id": row.get("item_id", ""),
            "time": row.get("timestamp", ""),
            "title": row.get("title", ""),
            "url": row.get("url", ""),
            "image": row.get("image_url", ""),
            "price": _number(row.get("listing_price")),
            "cost": _number(row.get("total_buy_est")),
            "margin": _number(row.get("margin_low")),
            "roi": _number(row.get("roi_low")),
            "resale": _number(row.get("resale_low")),
            "score": _number(row.get("opportunity_score")),
            "type": row.get("product_type", ""),
            "category": row.get("category", ""),
            "product": row.get("model", ""),
            "zone": row.get("price_zone", ""),
            "age": _number(row.get("age_minutes")),
            "risk": row.get("risk", ""),
            "reason": row.get("reason", ""),
            "fast_rate": _number(row.get("fast_sale_rate")),
            "fast_samples": _number(row.get("fast_sale_samples")),
            "fast_price": _number(row.get("fast_sale_price")),
            "max_offer": _number(row.get("max_offer")),
            **_analysis_fields(row),
        })
    alerts.reverse()
    return alerts


def _analysis_fields(row):
    """Analyse avec preuves, solidité, délai de revente et valeur (scanner)."""
    try:
        analysis = json.loads(row.get("analyse") or "null")
    except ValueError:
        analysis = None
    return {
        "statut": row.get("statut") or "AFFAIRE",
        "solidite": _number(row.get("solidite")),
        "delai": _number(row.get("delai_jours")),
        "valeur": _number(row.get("valeur")),
        "doutes": row.get("doutes") or "",
        "analysis": analysis,
        "description_lue": str(row.get("description_lue")).lower() == "true",
    }


def read_leads(limit=300):
    """Pistes du scanner : à négocier, ou rentables mais publiées il y a plus de 30 min."""
    path = DATA_DIR / "pistes.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    rows, seen = [], set()
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        item_id = str(row.get("item_id", ""))
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        rows.append({
            "source": "lead", "id": item_id, "time": row.get("timestamp", ""),
            "title": row.get("title", ""), "url": row.get("url", ""),
            "image": row.get("image_url", ""), "price": _number(row.get("listing_price")),
            "cost": _number(row.get("total_buy_est")), "margin": _number(row.get("margin_low")),
            "roi": _number(row.get("roi_low")), "resale": _number(row.get("resale_low")),
            "score": _number(row.get("opportunity_score")), "type": row.get("product_type", ""),
            "category": row.get("category", ""),
            "product": row.get("model", ""), "zone": row.get("price_zone", ""),
            "age": _number(row.get("age_minutes")), "risk": row.get("risk", ""),
            "reason": row.get("reason", ""),
            "fast_rate": _number(row.get("fast_sale_rate")),
            "fast_samples": _number(row.get("fast_sale_samples")),
            "fast_price": _number(row.get("fast_sale_price")),
            "max_offer": _number(row.get("max_offer")),
            **_analysis_fields(row),
        })
    return rows


def read_finds(limit=150):
    """Trouvailles des veilles « article précis » (trouvailles_*.jsonl)."""
    finds = []
    for path in DATA_DIR.glob("trouvailles_*.jsonl"):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            finds.append({
                "source": "scalp",
                "id": str(row.get("id", "")),
                "time": row.get("time", ""),
                "title": row.get("title", ""),
                "url": row.get("url", ""),
                "image": row.get("image", ""),
                "price": _number(row.get("price")),
                "cost": _number(row.get("cost")),
                "margin": None, "roi": None, "resale": None, "score": None,
                "type": "SCALP",
                "product": row.get("article") or path.stem.removeprefix("trouvailles_"),
                "zone": "SUSPECT" if row.get("verdict") == "suspect" else "",
                "age": None,
                "risk": "prix très bas : vérifier" if row.get("verdict") == "suspect" else "",
                "reason": row.get("status", ""),
                "fast_rate": _number(row.get("fast_sale_rate")),
                "fast_samples": _number(row.get("fast_sale_samples")),
                "fast_price": _number(row.get("fast_sale_price")),
            })
    finds.sort(key=lambda row: row["time"], reverse=True)
    return finds[:limit]


def read_repairs(limit=200):
    """Annonces du mode « À réparer » (runtime_data/reparations.jsonl)."""
    path = DATA_DIR / "reparations.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        lines = []
    from repair_intake import saved
    from repair_investigation import investigate_repair
    lines.extend(saved(DATA_DIR, limit))
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        evidence = row.get("enquete")
        if not isinstance(evidence, dict):
            evidence = investigate_repair(row.get("title"), row.get("description"))
        rows.append({
            "source": "resale_intake" if row.get("intent") == "resale" else "repair",
            "manual": bool(row.get("manuel")),
            "price_type": row.get("price_type") or ("minimum" if "offre minimale" in
                                                     str(row.get("title", "")).casefold() else "asking"),
            "id": str(row.get("id", "")),
            "time": row.get("time", ""),
            "title": row.get("title", ""),
            "url": row.get("url", ""),
            "image": row.get("image", ""),
            "price": _number(row.get("prix")),
            "cost": round(sum(_number(row[k]) for k in ("prix", "pieces", "frais")), 2)
                    if all(_number(row.get(k)) is not None for k in ("prix", "pieces", "frais")) else None,
            "margin": _number(row.get("marge")),
            "roi": None,
            "resale": _number(row.get("revente")),
            "score": None,
            "type": "FONCTIONNEL DÉCLARÉ" if row.get("intent") == "resale" else "REPARATION",
            "product": row.get("modele", ""),
            "zone": row.get("statut", ""),
            "age": _number(row.get("age_minutes")),
            "age_source": row.get("age_source"),
            "risk": "manque : " + ", ".join(row.get("manque") or []) if row.get("manque") else "",
            "reason": "panne : " + ", ".join(row.get("pannes") or []) if row.get("pannes") else "",
            "max_offer": row.get("plafond"),
            "parts": _number(row.get("pieces")),
            "fees": _number(row.get("frais")),
            "repair_status": "" if row.get("intent") == "resale" else row.get("statut", ""),
            "family": row.get("famille") or ("" if row.get("manuel") else "console"),
            "verification": row.get("verification", ""),
            "repair_discovery": bool(row.get("decouverte")),
            "repair_availability": row.get("disponibilite"),
            "repair_detail_read": bool(row.get("description_lue")),
            "repair_evidence": evidence,
            "marge_min": _number(row.get("marge_min")),
            "fast_rate": None, "fast_samples": None, "fast_price": None,
        })
    rows.sort(key=lambda x: x["time"], reverse=True)
    # Une annonce revue plusieurs fois : on garde la plus récente évaluation.
    unique = {}
    for row in rows:
        unique.setdefault(row["id"], row)
    return list(unique.values())


def read_discoveries(limit=150):
    """Produits hors liste nettement sous le prix d'annonces semblables."""
    path = DATA_DIR / "decouvertes.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    rows, seen = [], set()
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        item_id = str(row.get("id", ""))
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        examples = "; ".join(f"{e.get('titre', '')[:40]} {e.get('prix', 0):.0f} €"
                             for e in row.get("exemples", [])[:2])
        rows.append({
            "source": "discovery", "id": item_id, "time": row.get("time", ""),
            "title": row.get("title", ""), "url": row.get("url", ""),
            "image": row.get("image", ""), "price": _number(row.get("prix")),
            "cost": None, "margin": None, "roi": None, "resale": None, "score": None,
            "type": "DECOUVERTE", "product": row.get("recherche", ""),
            "zone": "DECOUVERTE", "age": _number(row.get("age_minutes")),
            "risk": "Non validé : aucun prix de revente vérifié pour ce produit",
            "reason": (f"{row.get('comparables', '?')} prix demandés comparables, médiane "
                       f"{_number(row.get('mediane')) or 0:.0f} €"
                       + (f" · repère bas : {float(row['competitive_ask']):.0f} €" if _number(row.get("competitive_ask")) is not None else "")
                       + (f" · {int(row['distinct_sellers'])} vendeurs identifiés" if _number(row.get("distinct_sellers")) else "")
                       + (f" · ex. {examples}" if examples else "")),
            "ratio": _number(row.get("ratio")), "comparables": row.get("comparables"),
            "median": _number(row.get("mediane")),
            "fast_rate": None, "fast_samples": None, "fast_price": None, "max_offer": None,
        })
    return rows


def read_speed(limit=40):
    """Fusionne les fichiers de vitesse (scanner général + chaque veille)."""
    products, events = {}, []
    for path in sorted(DATA_DIR.glob("vitesse_*.json")):
        tracker = SalesVelocity(path)
        for row in tracker.summary(limit=200):
            current = products.get(row["product"])
            if current is None or row["samples"] > current["samples"]:
                products[row["product"]] = row
        events.extend(tracker.events)
    ranked = sorted(products.values(),
                    key=lambda row: (row["fast_rate"], row["samples"]), reverse=True)
    events.sort(key=lambda event: event.get("at", 0), reverse=True)
    day_ago = time.time() - 86400
    return {
        "products": ranked[:limit],
        "events": events[:40],
        "fast_24h": sum(1 for e in events if e.get("fast") and e.get("at", 0) >= day_ago),
    }


def base_url():
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    return os.getenv("VINTED_BASE_URL") or cfg.get("base_url") or "https://www.vinted.be"


def config_seconds(key, default):
    """Pause réglée dans config.json (mode discret : 600 s pour le scanner,
    1800 s pour « À réparer »), sinon la valeur par défaut."""
    try:
        value = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get(key)
        return float(value) if value else float(default)
    except (OSError, ValueError, TypeError):
        return float(default)


# ------------------------------------------------------------------ processus

class Job:
    _ids = itertools.count(1)

    def __init__(self, kind, label, argv, repeat=False, pause=60):
        self.id = next(self._ids)
        self.kind, self.label, self.argv = kind, label, argv
        self.repeat, self.pause = repeat, pause
        self.lines: deque[tuple[int, str]] = deque(maxlen=MAX_LOG_LINES)
        self.line_no = 0
        self.started = time.time()
        self.ended = None
        self.returncode = None
        self.result = None
        self.runs = 0
        self.failures = 0
        self.blocked_since = None
        self.blocked_count = 0
        self.next_run_at = None
        self.stopping = False
        self.proc: asyncio.subprocess.Process | None = None

    def log(self, text):
        self.line_no += 1
        self.lines.append((self.line_no, text))

    def to_dict(self):
        return {
            "id": self.id, "kind": self.kind, "label": self.label,
            "running": self.ended is None, "started": self.started,
            "ended": self.ended, "returncode": self.returncode,
            "runs": self.runs, "repeat": self.repeat, "result": self.result,
            "blocked_since": self.blocked_since,
            "blocked_count": self.blocked_count,
            "next_run_at": self.next_run_at,
            "last_line": self.lines[-1][1] if self.lines else "",
            "browser_failed": any(("chromium" in line.casefold()
                                   and ("absent" in line.casefold() or "ne démarre pas" in line.casefold()))
                                  for _, line in self.lines)
                and not any("Cycle |" in line or "Santé WEB" in line for _, line in self.lines),
        }


def blocked_wait_seconds(count):
    """Attente après le n-ième refus 403 d'affilée : 1 h, 2 h, 4 h puis 6 h.

    Un 403 est un refus de la protection anti-robot de Vinted, pas un simple
    freinage : réessayer souvent prolonge le blocage. On espace donc les essais
    au lieu de tenter de le contourner.
    """
    return min(BLOCKED_MAX_SECONDS, BLOCKED_RETRY_SECONDS * 2 ** max(0, count - 1))


def format_wait(seconds):
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d}" if rest else f"{hours} h"


class JobManager:
    def __init__(self):
        self.jobs: dict[int, Job] = {}

    def start(self, kind, params):
        label, argv, repeat, pause = build_command(kind, params)
        job = Job(kind, label, argv, repeat, pause)
        self.jobs[job.id] = job
        asyncio.get_running_loop().create_task(self._run(job))
        # On ne garde que les 30 derniers processus terminés.
        finished = [j for j in self.jobs.values() if j.ended is not None]
        for old in sorted(finished, key=lambda j: j.started)[:-30]:
            self.jobs.pop(old.id, None)
        return job

    async def _run(self, job):
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
               "VINTED_DATA_DIR": str(DATA_DIR)}
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        try:
            while True:
                job.runs += 1
                run_started_line = job.line_no
                job.log(f"▶ lancement {job.runs} : {' '.join(job.argv[1:])}")
                job.proc = await asyncio.create_subprocess_exec(
                    *job.argv, cwd=str(ROOT), env=env,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                    creationflags=flags,
                )
                async for raw in job.proc.stdout:
                    line = raw.decode("utf-8", "replace").rstrip()
                    if line.startswith(RESULT_MARKER):
                        try:
                            job.result = json.loads(line[len(RESULT_MARKER):])
                        except ValueError:
                            pass
                        continue
                    job.log(line)
                job.returncode = await job.proc.wait()
                job.log(f"■ terminé (code {job.returncode})")
                if not job.repeat or job.stopping:
                    break
                # Après un échec (souvent un freinage HTTP 429 de Vinted), on
                # attend de plus en plus longtemps : 2×, 4×… jusqu'à 15 min.
                job.failures = job.failures + 1 if job.returncode else 0
                wait = min(900.0, job.pause * (2 ** job.failures))
                blocked = job.returncode and any(
                    "HTTP 403" in text for n, text in job.lines if n > run_started_line)
                job.blocked_since = (job.blocked_since or time.time()) if blocked else None
                job.blocked_count = job.blocked_count + 1 if blocked else 0
                if blocked:
                    wait = blocked_wait_seconds(job.blocked_count)
                    job.log(f"… Vinted refuse l'accès (HTTP 403, refus n° {job.blocked_count}) : "
                            f"nouvel essai dans {format_wait(wait)}, sans contournement.")
                else:
                    job.log(f"… relance dans {wait:.0f} s"
                            + (" (Vinted a freiné, pause allongée)" if job.failures else ""))
                job.next_run_at = time.time() + wait
                for _ in range(int(wait)):
                    if job.stopping:
                        break
                    await asyncio.sleep(1)
                job.next_run_at = None
                if job.stopping:
                    break
        except Exception as exc:  # un processus en échec ne doit pas tuer l'interface
            job.log(f"Erreur : {type(exc).__name__} {exc}")
        finally:
            job.ended = time.time()

    def stop(self, job):
        job.stopping = True
        proc = job.proc
        if proc is None or proc.returncode is not None:
            return
        if os.name == "nt":
            # Arrête aussi les navigateurs Chromium lancés par le script.
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, check=False)
        else:
            proc.terminate()


def _text(params, key, limit=80):
    value = " ".join(str(params.get(key) or "").split())
    if len(value) > limit:
        raise web.HTTPBadRequest(text=f"{key} trop long")
    return value


def _positive(params, key, low, high, default=None):
    value = params.get(key)
    if value in (None, ""):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text=f"{key} invalide") from None
    if not low <= number <= high:
        raise web.HTTPBadRequest(text=f"{key} hors limites ({low}-{high})")
    return number


def build_command(kind, params):
    """Traduit un formulaire de l'interface en ligne de commande sûre."""
    python = [sys.executable, "-u"]
    if kind == "scan":
        repeat = bool(params.get("loop"))
        pause = _positive(params, "pause", 15, 3600, config_seconds("scan_pause_seconds", 60))
        return ("Scanner général" + (" (continu)" if repeat else ""),
                python + ["vinted_api_light.py"], repeat, pause)

    if kind == "missed":
        import missed_listings
        item_id = missed_listings.extract_item_id(params.get("lien"))
        if not item_id:
            raise web.HTTPBadRequest(text="Colle le lien d'une annonce Vinted (…/items/123456789)")
        note = " ".join(str(params.get("note", "")).split())[:300]
        # Forme --option=valeur : un texte qui commence par « - » reste une valeur.
        argv = python + ["missed_listings.py", f"https://www.vinted.be/items/{item_id}", f"--note={note}"]
        title = _text(params, "titre", 200)
        if title:
            # Saisie manuelle quand Vinted refuse de montrer la page.
            price = _positive(params, "prix", 0.5, 10000)
            if price is None:
                raise web.HTTPBadRequest(text="Indique aussi le prix de l'annonce")
            description = str(params.get("description") or "").strip()[:4000]
            argv += [f"--titre={title}", f"--prix={price:g}", f"--description={description}",
                     f"--etat={_text(params, 'etat', 60)}"]
        return (f"Annonce manquée {item_id}" + (" (saisie manuelle)" if title else ""),
                argv, False, 0)

    if kind == "repair":
        import repair_mode as rm
        argv = python + ["repair_scanner.py"]
        family = params.get("family")
        if params.get("known_only") is True:
            argv += ["--known-only"]
        if family not in (None, ""):
            if family not in rm.FAMILIES:
                raise web.HTTPBadRequest(text="Famille de réparation inconnue")
            argv += ["--family", family]
        limits = {
            "min_price": _positive(params, "min_price", 0, 10000),
            "max_price": _positive(params, "max_price", 0.01, 10000),
            "min_margin": _positive(params, "min_margin", 0, 10000),
        }
        if (limits["min_price"] is not None and limits["max_price"] is not None
                and limits["min_price"] > limits["max_price"]):
            raise web.HTTPBadRequest(text="Le prix minimum dépasse le prix maximum")
        for key, value in limits.items():
            if value is not None:
                argv += ["--" + key.replace("_", "-"), f"{value:g}"]
        if params.get("loop"):
            interval = _positive(params, "interval", 60, 7200,
                                 config_seconds("repair_pause_seconds", 300))
            argv += ["--interval", f"{interval:g}"]
            return ("À réparer (continu)", argv, False, 0)
        return ("À réparer (un passage)", argv + ["--once"], False, 0)

    article = _text(params, "article")
    if len(article) < 2:
        raise web.HTTPBadRequest(text="Indique un article (ex. Nintendo Switch OLED)")
    aliases = [a for a in (" ".join(str(x).split()) for x in params.get("aliases") or []) if a][:5]
    max_price = _positive(params, "max_price", 1, 20000)
    lots = bool(params.get("lots"))

    if kind == "watch":
        argv = python + ["watch_finder.py", article]
        for alias in aliases:
            argv += ["--alias", alias[:80]]
        if max_price is not None:
            argv += ["--max-price", f"{max_price:g}"]
        argv += ["--duration-minutes", f"{_positive(params, 'duration', 1, 1440, 240):g}",
                 "--interval", f"{_positive(params, 'interval', 15, 900, 45):g}",
                 "--heartbeat-minutes", "0"]
        if lots:
            argv.append("--lots")
        return (f"Scalp : {article}", argv, False, 0)

    if kind == "cheapest":
        argv = python + ["cheapest_finder.py", article, "--json",
                         "--top", f"{int(_positive(params, 'top', 1, 30, 10)):d}",
                         "--pages", f"{int(_positive(params, 'pages', 1, 10, 4)):d}"]
        if max_price is not None:
            argv += ["--max-price", f"{max_price:g}"]
        min_price = _positive(params, "min_price", 0, 20000)
        if min_price is not None:
            argv += ["--min-price", f"{min_price:g}"]
        if lots:
            argv.append("--lots")
        return (f"Moins cher : {article}", argv, False, 0)

    raise web.HTTPBadRequest(text="Type de tâche inconnu")


# ------------------------------------------------------------------ HTTP

@web.middleware
async def same_origin_only(request, handler):
    """Bloque les requêtes envoyées par d'autres sites vers ce serveur local."""
    if request.method != "GET":
        origin = request.headers.get("Origin")
        if origin and origin != f"http://{request.host}":
            raise web.HTTPForbidden(text="Origine refusée")
    return await handler(request)


# ------------------------------------------------------------- accès mobile

TOKEN_PATH = DATA_DIR / "code_acces_mobile.txt"
TOKEN_COOKIE = "mbk_acces"


def access_token():
    """Code d'accès des iPhone/iPad, créé une fois et gardé dans runtime_data/."""
    try:
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if len(token) < 16:
        token = secrets.token_urlsafe(18)
        TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_PATH.write_text(token, encoding="utf-8")
    return token


def is_local(request):
    try:
        return ipaddress.ip_address(request.remote or "").is_loopback
    except ValueError:
        return False


def make_token_guard(token):
    """Le PC passe librement ; un autre appareil doit présenter le code une
    fois (lien ?code=…), qui devient un cookie valable un an."""
    @web.middleware
    async def token_guard(request, handler):
        if is_local(request):
            return await handler(request)
        given = request.query.get("code", "")
        if given and hmac.compare_digest(given, token):
            response = web.HTTPFound("/")
            response.set_cookie(TOKEN_COOKIE, token, max_age=365 * 86400,
                                httponly=True, samesite="Strict")
            raise response
        if hmac.compare_digest(request.cookies.get(TOKEN_COOKIE, ""), token):
            return await handler(request)
        raise web.HTTPUnauthorized(
            text="MBK Scanner : ouvre le lien avec le code d'accès affiché sur le PC.",
        )
    return token_guard


def lan_address():
    """Adresse du PC sur le Wi-Fi (aucun paquet n'est envoyé)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


async def page(_request):
    return web.FileResponse(UI_PATH, headers={"Cache-Control": "no-store"})


def read_repair_pass():
    try:
        row = json.loads((DATA_DIR / "reparations_dernier_passage.json").read_text(encoding="utf-8"))
        return row if isinstance(row, dict) and row.get("kind") == "repair_pass" else None
    except (OSError, ValueError):
        return None


async def overview(request):
    manager: JobManager = request.app["jobs"]
    finds_paths = sorted(DATA_DIR.glob("trouvailles_*.jsonl"))
    speed_paths = sorted(DATA_DIR.glob("vitesse_*.json"))
    alerts = cached_by_mtime("alerts", [DATA_DIR / "alertes.csv"], read_alerts)
    finds = cached_by_mtime("finds", finds_paths, read_finds)
    repairs = cached_by_mtime("repairs", [DATA_DIR / "reparations.jsonl", DATA_DIR / "reparations_manuelles.sqlite3"], read_repairs)
    discoveries = cached_by_mtime("discoveries", [DATA_DIR / "decouvertes.jsonl"],
                                  read_discoveries)
    leads = cached_by_mtime("leads", [DATA_DIR / "pistes.jsonl"], read_leads)
    import learning
    model = cached_by_mtime("model", [learning.MODEL_PATH], learning.load_active_model)
    decided = cached_by_mtime("decided", [learning.DECISIONS_PATH, learning.PURCHASES_PATH],
                              _decided_ids)
    # On corrige l'affichage sans réécrire les historiques ni muter le cache.
    alerts = [reclassify_legacy_row(row) for row in alerts]
    leads = [reclassify_legacy_row(row) for row in leads]
    finds, repairs, discoveries = [[dict(row) for row in rows] for rows in (finds, repairs, discoveries)]
    for row in (*alerts, *finds, *repairs, *discoveries, *leads):
        if row.get("history_review"):
            proof = row["history_review"]
            row["product"] = ", ".join(proof["observed_platforms"]) or "Plateforme non identifiée"
        # Une cote apprise ne peut pas réhabiliter un modèle incertain.
        row["learned"] = round(model.score(row), 4) if model and not row.get("history_review") else None
        row["decision"] = decided.get(row["id"])
    return web.json_response({
        "alerts": alerts,
        "finds": finds,
        "repairs": [r for r in repairs if r["source"] == "repair"],
        "resale_candidates": [r for r in repairs if r["source"] == "resale_intake"],
        "discoveries": discoveries,
        "leads": leads,
        "learned_sort": bool(model),
        "new_tools": True,
        "manual_repair": True,
        "marketplace_import": True,
        "open_repair": True,
        "repair_last_pass": cached_by_mtime("repair_pass", [DATA_DIR / "reparations_dernier_passage.json"], read_repair_pass),
        "review_only": bool(request.app.get("review_only")),
        "speed": cached_by_mtime("speed", speed_paths, read_speed),
        "jobs": [job.to_dict() for job in sorted(
            manager.jobs.values(), key=lambda j: j.started, reverse=True)],
        "base_url": base_url(),
        "now": time.time(),
    })


def _words(value, limit=40):
    if isinstance(value, str):
        value = value.split(",")
    words = []
    for word in value or []:
        word = " ".join(str(word).split())[:60]
        if word and word not in words:
            words.append(word)
    return words[:limit]


def _money(value, high=5000):
    if value in (None, ""):
        return None
    try:
        number = float(str(value).replace(",", "."))
    except ValueError:
        raise web.HTTPBadRequest(text=f"Montant invalide : {value}") from None
    if not 0 <= number <= high:
        raise web.HTTPBadRequest(text=f"Montant hors limites : {value}")
    return round(number, 2)


def clean_repair_catalog(data):
    """Valide la liste « À réparer » envoyée par l'interface."""
    import repair_mode as rm
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="Format invalide")
    rules = dict(rm.DEFAULT_RULES)
    for key in rules:
        value = _money((data.get("regles") or {}).get(key), high=10000)
        if value is not None:
            rules[key] = value
    if "age_max_heures" in (data.get("regles") or {}):
        rules["age_max_heures"] = _money(data["regles"]["age_max_heures"], high=720) or 72
    models = []
    raw_models = data.get("modeles") or []
    if not isinstance(raw_models, list) or len(raw_models) > 100:
        raise web.HTTPBadRequest(text="Le catalogue doit contenir 100 modèles au maximum")
    for raw in raw_models:
        if not isinstance(raw, dict):
            continue
        name = " ".join(str(raw.get("nom", "")).split())[:80]
        variants = _words(raw.get("variantes"))
        if not name or not variants:
            raise web.HTTPBadRequest(text="Chaque modèle a besoin d'un nom et d'au moins un mot de recherche")
        faults = []
        for fault in (raw.get("pannes") or [])[:20]:
            fault_name = " ".join(str((fault or {}).get("nom", "")).split())[:60]
            words = _words((fault or {}).get("mots"))
            if fault_name and words:
                faults.append({"nom": fault_name, "mots": words,
                               "composants": _words(fault.get("composants")),
                               "piece": _money(fault.get("piece")),
                               **({"piece_disponible": fault["piece_disponible"]}
                                  if isinstance(fault.get("piece_disponible"), bool) else {})})
        model = {
            "nom": name, "actif": bool(raw.get("actif", True)),
            "variantes": variants, "exclure": _words(raw.get("exclure")),
            "revente_prudente": _money(raw.get("revente_prudente")),
            "pannes": faults,
        }
        family = raw.get("famille", "console")
        if family not in rm.FAMILIES:
            raise web.HTTPBadRequest(text="Famille de réparation inconnue")
        if "famille" in raw:
            model["famille"] = family
        if raw.get("verification"):
            model["verification"] = " ".join(str(raw["verification"]).split())[:350]
        searches = _words(raw.get("recherches"), limit=8)
        if searches:
            model["recherches"] = searches
        models.append(model)
    return {"_aide": data.get("_aide") or rm.load_catalog().get("_aide", ""),
            "regles": rules, "modeles": models}


async def repair_catalog_get(_request):
    import repair_mode as rm
    try:
        raw = json.loads(rm.CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {"regles": dict(rm.DEFAULT_RULES), "modeles": []}
    return web.json_response(raw)


async def repair_catalog_put(request):
    import repair_mode as rm
    try:
        data = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="JSON attendu") from None
    catalog = clean_repair_catalog(data)
    rm.save_catalog(catalog)
    return web.json_response({"saved": True, "modeles": len(catalog["modeles"])})


async def mobile_link(request):
    """Lien à ouvrir sur l'iPhone/iPad : montré uniquement sur le PC."""
    token = request.app.get("token")
    if not token or not is_local(request):
        return web.json_response({"enabled": bool(token), "url": None})
    port = request.url.port or 8765
    return web.json_response({
        "enabled": True,
        "url": f"http://{lan_address()}:{port}/?code={token}",
    })


async def sold_comparable_save(request):
    from sold_comparables import add_observation
    try:
        observation = await request.json()
        if not isinstance(observation, dict):
            raise ValueError("Format invalide")
        return web.json_response(await asyncio.to_thread(add_observation, DATA_DIR, observation))
    except (ValueError, TypeError) as exc:
        raise web.HTTPBadRequest(text=str(exc)) from None


async def sold_comparable_estimate(request):
    from sold_comparables import estimate_resale
    try:
        data = await request.json()
        if not isinstance(data, dict) or not isinstance(data.get("identity"), dict):
            raise ValueError("Identité du produit requise")
        if data.get("costs_eur") in (None, "") or data.get("desired_margin_eur") in (None, ""):
            raise ValueError("Indique les frais hors achat et la marge souhaitée")
        costs = _money(data["costs_eur"], high=10000)
        margin = _money(data["desired_margin_eur"], high=10000)
        acquisition_budget = None
        if data.get("mode") == "repair":
            import repair_mode
            rules = repair_mode.load_catalog()["regles"]
            margin = max(margin, float(rules["marge_min"]))
            acquisition_budget = float(rules["achat_max"])
        resale_row = None
        if data.get("mode") == "resale_intake":
            candidate_id = data.get("id")
            resale_row = next((r for r in read_repairs(limit=500)
                               if r["id"] == candidate_id and r["source"] == "resale_intake"), None)
            if resale_row is None:
                raise ValueError("Piste à comparer introuvable.")
            if data["identity"].get("condition") != "working":
                raise ValueError("Compare à des appareils fonctionnels du même modèle et état.")
            if resale_row["price_type"] == "minimum":
                raise ValueError("Offre minimale : renseigne un prix ferme avant de juger la décote.")
            from repair_mode import load_catalog
            rules = load_catalog()["regles"]
            margin = max(100.0, margin, float(rules["marge_min"]))
        result = await asyncio.to_thread(
            estimate_resale, DATA_DIR, data["identity"], data.get("marketplace"), data.get("country"),
            costs_eur=costs, desired_margin_eur=margin,
        )
        result["effective_margin_eur"] = margin
        if acquisition_budget is not None:
            result["max_purchase_eur"] = None
            result["acquisition_budget_eur"] = acquisition_budget
        if resale_row is not None:
            price = resale_row["price"]
            usual = result["usual_sold_price_eur"]
            sale = result["conservative_resale_eur"]
            ceiling = result["max_purchase_eur"]
            cap = min(300.0, float(rules["achat_max"]))
            result.update(
                reference_status="confirmed_sales" if usual is not None else "insufficient_data",
                discount_eur=round(usual - price, 2) if usual is not None else None,
                discount_pct=round(100 * (usual - price) / usual, 1) if usual else None,
                estimated_margin_eur=round(sale - price - costs, 2) if sale is not None else None,
                max_purchase_eur=min(ceiling, cap) if ceiling is not None else None,
            )
        return web.json_response(result)
    except (ValueError, TypeError) as exc:
        raise web.HTTPBadRequest(text=str(exc)) from None


def _repair_economics(data):
    from repair_economics import evaluate_economics
    from sold_comparables import confirmed_working_sales
    from repair_mode import load_catalog

    if not isinstance(data, dict) or not isinstance(data.get("identity"), dict):
        raise ValueError("Identité du produit requise.")
    candidate_id = data.get("id")
    if not isinstance(candidate_id, str) or not candidate_id or len(candidate_id) > 160:
        raise ValueError("Annonce requise.")
    row = next((r for r in read_repairs(limit=500) if r["id"] == candidate_id and r["source"] == "repair"), None)
    if row is None:
        raise ValueError("Annonce introuvable. Analyse et enregistre d'abord cette piste dans À réparer.")

    identity = {**data["identity"], "condition": "working"}
    model = identity.get("model")
    sales = confirmed_working_sales(DATA_DIR, identity, data.get("marketplace"), data.get("country"))
    rules = load_catalog()["regles"]
    money_keys = ("inbound_shipping", "buyer_protection", "resale_fees", "labor", "reserves")
    costs = {key: _money(data.get(key), high=10000) for key in money_keys}

    def proof(key):
        value = data.get(key)
        if not isinstance(value, str) or len(value) > 2000:
            return ""
        return " ".join(value.split())

    issues = []
    if not proof("model_evidence"):
        issues.append("Confirmer le modèle et la variante (étiquette ou photo).")
    if not proof("diagnosis_evidence"):
        issues.append("Confirmer la panne et les fonctions testées avant de chiffrer.")
    if data.get("listing_confirmed") is not True:
        issues.append("Revérifier le prix et la disponibilité de l'annonce.")
    if row.get("price_type") == "minimum":
        issues.append("Offre minimale et non prix ferme : aucun verdict d'achat à ce prix.")
    evidence = row.get("repair_evidence") or {}
    risks = {r.get("code") for r in (evidence.get("risks") or []) if isinstance(r, dict)}
    for code, label in {
        "lock": "verrouillage signalé",
        "battery_swollen": "batterie gonflée",
        "water": "liquide ou oxydation",
        "contradiction": "déclarations contradictoires",
        "lot": "lot non comparable à une unité",
    }.items():
        if code in risks:
            issues.append(label)
    if evidence.get("safety_blocked") and not risks.intersection({"battery_swollen", "water"}):
        issues.append("Risque matériel de sécurité non résolu.")
    if row.get("repair_availability") in {"sold", "reserved", "removed", "unavailable", "vendue", "reservee", "retiree"}:
        issues.append("Annonce signalée non disponible.")

    part_rows, quote = (), None
    kind = data.get("repair_kind")
    source = proof("repair_reference")
    details = proof("repair_evidence")
    repair_cost = _money(data.get("repair_cost"), high=10000)
    if kind in {"part", "quote"}:
        if not source or not details or repair_cost is None:
            issues.append("Indiquer la référence, la preuve et le coût complet de la solution.")
        proof_row = {"exact_model": model, "delivered_cost": repair_cost,
                     "evidence": (source + " — " + details) if source and details else ""}
        if kind == "part":
            part_rows = ({**proof_row, "exact_compatibility": data.get("compatible") is True,
                          "deliverable": data.get("deliverable") is True},)
        else:
            quote = {**proof_row, "parts_not_needed": data.get("compatible") is True,
                     "labor_included": data.get("deliverable") is True}

    return evaluate_economics(exact_model=model, asking_price=row["price"], parts=part_rows,
                              part_free_quote=quote, verified_sales=sales,
                              min_margin=rules["marge_min"], max_purchase=rules["achat_max"],
                              blocking_risks=issues, **costs)


async def repair_economics(request):
    try:
        data = await request.json()
        return web.json_response(await asyncio.to_thread(_repair_economics, data))
    except (ValueError, TypeError) as exc:
        raise web.HTTPBadRequest(text=str(exc)) from None


async def rank_benchmark_template(_request):
    from qa_offline.rank_benchmark import template_csv
    return web.Response(text=template_csv(), content_type="text/csv", charset="utf-8",
                        headers={"Content-Disposition": 'attachment; filename="radar-benchmark.csv"'})


async def rank_benchmark_run(request):
    from qa_offline.rank_benchmark import evaluate_csv
    limit = 256_000
    if request.content_length is not None and request.content_length > limit:
        raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=request.content_length)
    try:
        data = await request.json()
        if not isinstance(data, dict) or not isinstance(data.get("csv"), str):
            raise ValueError("Un CSV annoté est requis")
        if len(data["csv"].encode("utf-8")) > limit - 2000:
            raise ValueError("CSV trop volumineux")
        minimum = _money(data.get("margin_min"), high=10000)
        return web.json_response(await asyncio.to_thread(
            evaluate_csv, data["csv"], cutoff=data.get("cutoff") or None,
            margin_min=100 if minimum is None else minimum,
            synthetic=data.get("synthetic") is True,
        ))
    except (ValueError, TypeError) as exc:
        raise web.HTTPBadRequest(text=str(exc)) from None


async def manual_repair(request):
    from repair_intake import candidate, store
    import repair_mode
    try:
        data = await request.json()
        row = candidate(data, repair_mode.load_catalog())
        if data.get("save") is True:
            await asyncio.to_thread(store, DATA_DIR, row)
        return web.json_response({"saved": data.get("save") is True, "repair": row})
    except (ValueError, TypeError) as exc:
        raise web.HTTPBadRequest(text=str(exc)) from None


async def import_repair_listings(request):
    from repair_intake import batch_candidate, store_many
    from repair_mode import load_catalog
    try:
        if request.content_length is not None and request.content_length > 150_000:
            raise ValueError("Import trop volumineux.")
        body = await request.read()
        if len(body) > 150_000:
            raise ValueError("Import trop volumineux.")
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
            raise ValueError("Liste d'annonces requise.")
        mode = data.get("mode", "repair")
        if mode not in {"repair", "resale"}:
            raise ValueError("Choisis un mode d’import.")
        result = await asyncio.to_thread(batch_candidate, data["rows"], load_catalog(), mode=mode)
        accepted = [{"line": a["index"] + 1, "repair": a["candidate"]} for a in result["accepted"]]
        rejected = [{"line": a["index"] + 1, "reason": a["error"]} for a in result["errors"]]
        saved_count = (await asyncio.to_thread(store_many, DATA_DIR, [a["repair"] for a in accepted])
                       if data.get("save") is True and accepted else 0)
        return web.json_response({"accepted": accepted, "rejected": rejected, "saved": saved_count})
    except (ValueError, TypeError) as exc:
        raise web.HTTPBadRequest(text=str(exc)) from None


async def local_browser_check(request):
    """Utilise exactement le lecteur du scanner, mais uniquement sur une page locale."""
    from web_catalog import CatalogUnavailable, WebCatalog

    async def probe():
        async with WebCatalog("https://www.vinted.be", {}) as reader:
            await reader.context.route("**/*", lambda route: route.abort())
            fixture = await reader.context.new_page()
            await fixture.goto("about:blank")
            await fixture.set_content("<main>MBK contrôle local</main>")
            text = await fixture.locator("main").text_content()
            return text == "MBK contrôle local"

    lock = request.app["browser_check_lock"]
    if lock.locked():
        raise web.HTTPTooManyRequests(text="Test du navigateur déjà en cours")
    async with lock:
        try:
            ok = await asyncio.wait_for(probe(), timeout=12)
        except CatalogUnavailable as exc:
            return web.json_response({"ok": False, "reason": str(exc), "network_used": False})
        except (TimeoutError, RuntimeError):
            return web.json_response({"ok": False, "reason": "Le test local n'a pas terminé.", "network_used": False})
    return web.json_response({"ok": ok, "network_used": False})


async def check_photo(request):
    """Test local : aucun fichier conservé, aucun appel réseau."""
    from photo_condition import PhotoConditionAnalyzer

    limit = 5_000_000
    if request.content_type not in {"image/jpeg", "image/png", "image/webp", "application/octet-stream"}:
        raise web.HTTPUnsupportedMediaType(text="Choisis une image JPEG, PNG ou WebP")
    if request.content_length is not None and request.content_length > limit:
        raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=request.content_length)
    lock = request.app["photo_check_lock"]
    if lock.locked():
        raise web.HTTPTooManyRequests(text="Une photo est déjà en cours d’analyse")
    async with lock:
        raw = bytearray()
        async for part in request.content.iter_chunked(64 * 1024):
            if len(raw) + len(part) > limit:
                raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(raw) + len(part))
            raw.extend(part)
        result = await asyncio.to_thread(PhotoConditionAnalyzer(max_download_bytes=limit).analyze_bytes, bytes(raw))
        if request.query.get("vision") == "1" and result.get("status") != "invalid":
            from photo_semantic import analyze_photo
            model = os.getenv("MBK_VISION_MODEL", "qwen2.5-vl-3b-instruct")
            result["vision"] = await asyncio.to_thread(analyze_photo, bytes(raw), model=model)
    return web.json_response(result)


async def start_job(request):
    if request.app.get("review_only"):
        raise web.HTTPConflict(text="Ce tableau est réservé à la vérification. Gère le scanner depuis le tableau principal.")
    try:
        params = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="JSON attendu") from None
    job = request.app["jobs"].start(str(params.get("kind")), params)
    return web.json_response(job.to_dict())


def _job(request) -> Job:
    try:
        job_id = int(request.match_info["job_id"])
    except ValueError:
        raise web.HTTPNotFound() from None
    job = request.app["jobs"].jobs.get(job_id)
    if job is None:
        raise web.HTTPNotFound()
    return job


async def job_log(request):
    job = _job(request)
    since = int(request.query.get("since", "0") or 0)
    lines = [{"n": n, "text": text} for n, text in job.lines if n > since]
    return web.json_response({"job": job.to_dict(), "lines": lines})


async def stop_job(request):
    job = _job(request)
    request.app["jobs"].stop(job)
    return web.json_response(job.to_dict())


def _decided_ids():
    import learning
    decided = {}
    for row in learning._read_jsonl(learning.DECISIONS_PATH):
        decided[str(row.get("item_id"))] = row.get("motif")
    for row in learning.purchases():
        decided[str(row.get("item_id"))] = "achat"
    return decided


def _clean_id(value):
    return "".join(ch for ch in str(value or "") if ch.isdigit())[:20]


async def decision(request):
    """Décision avec motif. « Mauvais modèle » alimente aussi l'historique de
    faux positifs rejoué par test_false_positive_history.py."""
    import learning
    params = await _json(request)
    item_id, motif = _clean_id(params.get("id")), str(params.get("motif", ""))
    card = params.get("card") or {}
    if not item_id or motif not in learning.MOTIFS:
        raise web.HTTPBadRequest(text="Annonce ou motif invalide")
    learning.record_decision(item_id, motif, card)
    if motif == "mauvais_modele":
        _append_history(item_id, card, good=False)
    return web.json_response({"saved": True, "motif": learning.MOTIFS[motif]})


async def purchase(request):
    import learning
    params = await _json(request)
    item_id = _clean_id(params.get("id"))
    if not item_id:
        raise web.HTTPBadRequest(text="Annonce invalide")
    cost, resale = _money(params.get("cout_reel")), _money(params.get("revente_finale"))
    days = _money(params.get("delai_jours"), high=3650)
    if cost is None and resale is None:
        raise web.HTTPBadRequest(text="Indique au moins le coût réel ou le prix de revente")
    learning.record_purchase(item_id, params.get("card") or None, cost, resale, days)
    return web.json_response({"saved": True})


async def learning_report(_request):
    import learning
    bought = learning.purchases()
    sold = [p for p in bought if p.get("profit") is not None]
    return web.json_response({
        "rapport": learning.load_report(),
        "motifs": learning.MOTIFS,
        "decisions": len(learning._read_jsonl(learning.DECISIONS_PATH)),
        "achats": len(bought),
        "reventes": len(sold),
        "profit_total": round(sum(p["profit"] for p in sold), 2),
        "delai_moyen": round(sum(p.get("delai_jours") or 0 for p in sold) / len(sold), 1) if sold else None,
        "min_exemples": learning.MIN_LABELS, "min_positifs": learning.MIN_POSITIVES,
    })


async def learning_train(_request):
    import learning
    report = await asyncio.get_running_loop().run_in_executor(None, learning.evaluate_and_train)
    return web.json_response(report)


async def missed_list(_request):
    """Annonces que tu as trouvées avant le bot, avec le diagnostic."""
    import missed_listings
    rows = []
    try:
        lines = missed_listings.MISSED_PATH.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in reversed(lines[-100:]):
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return web.json_response({"manquees": rows})


async def _json(request):
    try:
        data = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="JSON attendu") from None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="JSON attendu")
    return data


def _append_history(item_id, params, good):
    title = " ".join(str(params.get("title", "")).split())[:200]
    if not title:
        return False
    existing = HISTORY_PATH.read_text(encoding="utf-8") if HISTORY_PATH.exists() else ""
    if f'"item_id": "{item_id}"' in existing:
        return False
    entry = {
        "origine": "interface", "item_id": item_id,
        "url": f"{base_url()}/items/{item_id}", "title": title,
        "price": str(_number(params.get("price")) or ""),
        "category": str(params.get("type", ""))[:30],
        "model": str(params.get("product", ""))[:80],
        "positif_utilisateur": bool(good),
        "enregistre_le": datetime.now().isoformat(timespec="seconds"),
    }
    with HISTORY_PATH.open("a", encoding="utf-8") as handle:
        if existing and not existing.endswith("\n"):
            handle.write("\n")
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return True


async def feedback(request):
    """👍 / 👎 depuis l'interface : alimente historique_annonces.jsonl, que
    test_false_positive_history.py rejoue pour empêcher les régressions."""
    try:
        params = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="JSON attendu") from None
    item_id = "".join(ch for ch in str(params.get("id", "")) if ch.isdigit())[:20]
    title = " ".join(str(params.get("title", "")).split())[:200]
    if not item_id or not title:
        raise web.HTTPBadRequest(text="Annonce incomplète")
    entry = {
        "origine": "interface",
        "item_id": item_id,
        "url": f"{base_url()}/items/{item_id}",
        "title": title,
        "price": str(_number(params.get("price")) or ""),
        "category": str(params.get("type", ""))[:30],
        "model": str(params.get("product", ""))[:80],
        "positif_utilisateur": bool(params.get("good")),
        "enregistre_le": datetime.now().isoformat(timespec="seconds"),
    }
    existing = HISTORY_PATH.read_text(encoding="utf-8") if HISTORY_PATH.exists() else ""
    if f'"item_id": "{item_id}"' in existing:
        return web.json_response({"saved": False, "reason": "déjà noté"})
    with HISTORY_PATH.open("a", encoding="utf-8") as handle:
        if existing and not existing.endswith("\n"):
            handle.write("\n")
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return web.json_response({"saved": True})


def create_app(token=None, *, review_only=False, autostart=False):
    middlewares = [same_origin_only]
    if token:
        middlewares.insert(0, make_token_guard(token))
    app = web.Application(middlewares=middlewares)
    app["jobs"] = JobManager()
    app["token"] = token
    app["review_only"] = review_only
    if autostart and not review_only:
        # Le 18/12/2026, un refus de Vinted (HTTP 403) a arrêté le scanner et
        # rien ne l'a relancé pendant 3 jours. Lancé ici en continu, il repart
        # tout seul après chaque échec (pause doublée jusqu'à 15 min).
        async def start_scanner(app):
            app["jobs"].start("scan", {"loop": True})    # pause : config.json
        app.on_startup.append(start_scanner)
    app.router.add_get("/api/mobile", mobile_link)
    app.router.add_post("/api/decision", decision)
    app.router.add_post("/api/purchase", purchase)
    app.router.add_get("/api/learning", learning_report)
    app.router.add_post("/api/learning/train", learning_train)
    app.router.add_get("/api/missed", missed_list)
    app.router.add_get("/api/repairs/catalog", repair_catalog_get)
    app.router.add_post("/api/repairs/manual", manual_repair)
    app.router.add_post("/api/repairs/import", import_repair_listings)
    app.router.add_post("/api/repairs/economics", repair_economics)
    app.router.add_post("/api/repairs/catalog", repair_catalog_put)
    app.router.add_get("/", page)
    app.router.add_get("/api/overview", overview)
    app["photo_check_lock"] = asyncio.Lock()
    app["browser_check_lock"] = asyncio.Lock()
    app.router.add_post("/api/check/browser", local_browser_check)
    app.router.add_post("/api/photo/check", check_photo)
    app.router.add_post("/api/sold-comparables", sold_comparable_save)
    app.router.add_post("/api/sold-comparables/estimate", sold_comparable_estimate)
    app.router.add_get("/api/rank-benchmark/template.csv", rank_benchmark_template)
    app.router.add_post("/api/rank-benchmark", rank_benchmark_run)
    app.router.add_post("/api/jobs", start_job)
    app.router.add_get("/api/jobs/{job_id}", job_log)
    app.router.add_post("/api/jobs/{job_id}/stop", stop_job)
    app.router.add_post("/api/feedback", feedback)

    async def stop_all(app):
        for job in app["jobs"].jobs.values():
            app["jobs"].stop(job)
    app.on_shutdown.append(stop_all)
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description="Interface locale du bot Vinted")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--review-only", action="store_true", help="Désactive le lancement de tâches scanner")
    parser.add_argument("--mobile", action="store_true",
                        help="Accessible aussi depuis l'iPhone/iPad sur le même Wi-Fi")
    parser.add_argument("--autostart", action="store_true",
                        help="Lance le scanner en continu dès l'ouverture, avec reprise automatique")
    args = parser.parse_args(argv)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{args.port}"
    print(f"MBK Scanner : {url}  (Ctrl+C pour arrêter)", flush=True)
    token = None
    host = "127.0.0.1"
    if args.mobile:
        token, host = access_token(), "0.0.0.0"
        mobile_url = f"http://{lan_address()}:{args.port}/?code={token}"
        print("\nSur ton iPhone / iPad (même Wi-Fi), ouvre dans Safari :", flush=True)
        print(f"    {mobile_url}\n", flush=True)
        print("Puis Partager > « Sur l'écran d'accueil » pour l'avoir comme une appli.", flush=True)
        print("Si Windows demande l'accès réseau, autorise « Réseaux privés ».\n", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    if args.autostart and not args.review_only:
        print("Scanner lancé en continu : il repart tout seul après un refus de Vinted.\n", flush=True)
    web.run_app(create_app(token, review_only=args.review_only, autostart=args.autostart),
                host=host, port=args.port, print=None)


if __name__ == "__main__":
    main()

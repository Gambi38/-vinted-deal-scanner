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

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("VINTED_DATA_DIR", str(ROOT / "runtime_data"))).expanduser()
UI_PATH = ROOT / "ui" / "index.html"
HISTORY_PATH = ROOT / "historique_annonces.jsonl"
CONFIG_PATH = ROOT / "config.json"
RESULT_MARKER = "@@RESULT@@"
MAX_LOG_LINES = 800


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
            "product": row.get("model", ""),
            "zone": row.get("price_zone", ""),
            "age": _number(row.get("age_minutes")),
            "risk": row.get("risk", ""),
            "reason": row.get("reason", ""),
            "fast_rate": _number(row.get("fast_sale_rate")),
            "fast_samples": _number(row.get("fast_sale_samples")),
            "fast_price": _number(row.get("fast_sale_price")),
            "max_offer": _number(row.get("max_offer")),
        })
    alerts.reverse()
    return alerts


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
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        rows.append({
            "source": "repair",
            "id": str(row.get("id", "")),
            "time": row.get("time", ""),
            "title": row.get("title", ""),
            "url": row.get("url", ""),
            "image": row.get("image", ""),
            "price": _number(row.get("prix")),
            "cost": None,
            "margin": _number(row.get("marge")),
            "roi": None,
            "resale": _number(row.get("revente")),
            "score": None,
            "type": "REPARATION",
            "product": row.get("modele", ""),
            "zone": row.get("statut", ""),
            "age": _number(row.get("age_minutes")),
            "risk": "manque : " + ", ".join(row.get("manque") or []) if row.get("manque") else "",
            "reason": "panne : " + ", ".join(row.get("pannes") or []) if row.get("pannes") else "",
            "max_offer": row.get("plafond"),
            "parts": _number(row.get("pieces")),
            "fees": _number(row.get("frais")),
            "repair_status": row.get("statut", ""),
            "fast_rate": None, "fast_samples": None, "fast_price": None,
        })
    rows.reverse()
    # Une annonce revue plusieurs fois : on garde la plus récente évaluation.
    unique = {}
    for row in rows:
        unique.setdefault(row["id"], row)
    return list(unique.values())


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
            "last_line": self.lines[-1][1] if self.lines else "",
        }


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
                job.log(f"… relance dans {wait:.0f} s"
                        + (" (Vinted a freiné, pause allongée)" if job.failures else ""))
                for _ in range(int(wait)):
                    if job.stopping:
                        break
                    await asyncio.sleep(1)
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
        pause = _positive(params, "pause", 15, 3600, 60)
        return ("Scanner général" + (" (continu)" if repeat else ""),
                python + ["vinted_api_light.py"], repeat, pause)

    if kind == "repair":
        argv = python + ["repair_scanner.py"]
        if params.get("loop"):
            argv += ["--interval", f"{_positive(params, 'interval', 60, 3600, 300):g}"]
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


async def overview(request):
    manager: JobManager = request.app["jobs"]
    finds_paths = sorted(DATA_DIR.glob("trouvailles_*.jsonl"))
    speed_paths = sorted(DATA_DIR.glob("vitesse_*.json"))
    return web.json_response({
        "alerts": cached_by_mtime("alerts", [DATA_DIR / "alertes.csv"], read_alerts),
        "finds": cached_by_mtime("finds", finds_paths, read_finds),
        "repairs": cached_by_mtime("repairs", [DATA_DIR / "reparations.jsonl"], read_repairs),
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
    for raw in (data.get("modeles") or [])[:40]:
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
                               "piece": _money(fault.get("piece"))})
        model = {
            "nom": name, "actif": bool(raw.get("actif", True)),
            "variantes": variants, "exclure": _words(raw.get("exclure")),
            "revente_prudente": _money(raw.get("revente_prudente")),
            "pannes": faults,
        }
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


async def start_job(request):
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


def create_app(token=None):
    middlewares = [same_origin_only]
    if token:
        middlewares.insert(0, make_token_guard(token))
    app = web.Application(middlewares=middlewares)
    app["jobs"] = JobManager()
    app["token"] = token
    app.router.add_get("/api/mobile", mobile_link)
    app.router.add_get("/api/repairs/catalog", repair_catalog_get)
    app.router.add_post("/api/repairs/catalog", repair_catalog_put)
    app.router.add_get("/", page)
    app.router.add_get("/api/overview", overview)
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
    parser.add_argument("--mobile", action="store_true",
                        help="Accessible aussi depuis l'iPhone/iPad sur le même Wi-Fi")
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
    web.run_app(create_app(token), host=host, port=args.port, print=None)


if __name__ == "__main__":
    main()

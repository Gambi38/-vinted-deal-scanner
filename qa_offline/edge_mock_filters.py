"""Run production UI in isolated, headless Edge against in-browser mock routes."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlparse
from unittest.mock import patch

HOST = "http://127.0.0.1:49100"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--edge", type=Path,
        default=Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
    ns = parser.parse_args()
    if not ns.edge.is_file():
        parser.error("Provide the installed Edge executable with --edge")
    sys.path.insert(0,str(ns.repo.resolve()))
    with tempfile.TemporaryDirectory(prefix="vinted-ui-mock-") as directory, patch.dict(
            os.environ,{"VINTED_DATA_DIR":directory},clear=False):
        run(ns.repo, ns.edge, directory)

def run(repo, executable, directory):
    import dashboard
    from aiohttp.web import HTTPBadRequest
    from playwright.sync_api import sync_playwright,expect
    assert dashboard.DATA_DIR.resolve()==Path(directory).resolve()
    page_html=(repo/"ui"/"index.html").read_bytes()
    captured, errors, blocked, failed, tests = [], [], [], [], []
    job={"id":"off1","label":"Fake repair job","kind":"repair","running":False,"last_line":""}
    now=datetime.now(timezone.utc).isoformat()
    offers=[
        {"id":"a","title":"Synthetic A at lower bounds","price":80,"margin":125,"repair_status":"AFFAIRE"},
        {"id":"b","title":"Synthetic B at upper bounds","price":150,"margin":126,"repair_status":"AFFAIRE"},
        {"id":"c","title":"Synthetic C below price","price":79.99,"margin":180,"repair_status":"AFFAIRE"},
        {"id":"d","title":"Synthetic D above price","price":150.01,"margin":145,"repair_status":"A_NEGOCIER"},
        {"id":"e","title":"Synthetic E below margin","price":95,"margin":124.99,"repair_status":"A_NEGOCIER"},
        {"id":"f","title":"Synthetic F unknown margin","price":96,"margin":None,"repair_status":"A_VERIFIER"},
    ]
    for row in offers:
        row.update(source="repair",product="Fixture",time=now,url="",image="")
    overview={"alerts":[],"finds":[],"leads":[],"discoveries":[],"repairs":offers,
              "jobs":[],"speed":{"fast_24h":0,"products":[],"events":[]}}
    def handle(route):
        req=route.request; parts=urlparse(req.url)
        path=parts.path
        if f"{parts.scheme}://{parts.netloc}"!=HOST:
            blocked.append(req.url)
            route.abort(); return
        if path=="/":
            route.fulfill(status=200,content_type="text/html; charset=UTF-8",body=page_html)
        elif path=="/api/overview":
            route.fulfill(json=overview)
        elif path=="/api/mobile":
            route.fulfill(json={"url":None,"enabled":False})
        elif path=="/api/repairs/catalog":
            route.fulfill(json={"regles":{"achat_max":300,"marge_min":100},"modeles":[]})
        elif path=="/api/jobs" and req.method=="POST":
            payload=req.post_data_json
            try:
                _,argv,repeat,_=dashboard.build_command(payload["kind"],payload)
            except HTTPBadRequest as exc:
                route.fulfill(status=400,body=exc.text); return
            captured.append({"body":payload,"argv":argv,"repeat":repeat})
            overview["jobs"]=[job]
            route.fulfill(json=job)
        elif path=="/api/jobs/off1":
            route.fulfill(json={"job":job,"lines":[]})
        elif path=="/favicon.ico":
            route.fulfill(status=204)
        else:
            failed.append(path);route.fulfill(status=404,body="Fixture route missing")
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(executable),headless=True,args=[
            "--disable-background-networking","--disable-sync","--no-first-run",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost",
        ])
        try:
            ctx=browser.new_context(service_workers="block")
            ctx.route("**/*",handle)
            page=ctx.new_page()
            page.on("pageerror",lambda e: errors.append(str(e)))
            page.goto(HOST+"/",wait_until="domcontentloaded")
            page.locator('nav button[data-tab="repair"]').click()
            cards=page.locator("#repair-cards .card")
            expect(cards).to_have_count(6)
            tests.append("mock results displayed")
            page.locator("#r-min").fill("80")
            page.locator("#r-max").fill("150")
            page.locator("#r-margin").fill("125")
            expect(cards).to_have_count(2)
            assert [r.split(" at ")[0] for r in page.locator("#repair-cards .title").all_text_contents()]==["Synthetic A","Synthetic B"]
            tests.append("inclusive min/max prices and margin; four invalid/unknown excluded")
            page.locator("#repair-once").click()
            expect(page.locator("#log-title")).to_have_text(job["label"])
            # Mode discret (21/12/2026) : l'intervalle n'est plus envoyé par la
            # page, le serveur le lit dans config.json (repair_pause_seconds).
            assert len(captured)==1 and captured[0]["body"]=={
                "kind":"repair","loop":False,
                "min_price":80,"max_price":150,"min_margin":125}
            argv=captured[0]["argv"]
            for flag,value in (("--min-price",80),("--max-price",150),("--min-margin",125)):
                assert float(argv[argv.index(flag)+1])==value
            assert "--once" in argv and not captured[0]["repeat"]
            tests.append("Un passage passes all filters through real dashboard command validation")
            page.locator("#r-min").fill("151")
            expect(page.locator("#r-result")).to_contain_text("minimum")
            page.locator("#repair-once").click()
            assert len(captured)==1
            tests.append("invalid inverted filter refused without any new request")
            page.locator("#r-reset").click()
            expect(cards).to_have_count(6)
            tests.append("reset restores all six results")
            page.locator("#r-status").select_option("A_VERIFIER")
            expect(cards).to_have_count(1)
            expect(page.locator("#repair-cards .title")).to_have_text("Synthetic F unknown margin")
            tests.append("status filter isolates manual review")
            assert not errors,errors
            assert not blocked,blocked
            assert not failed,failed
            version=browser.version
        finally:
            browser.close()
    print(json.dumps({"edge_version":version,"passed":len(tests),"checks":tests,
                      "job_post_requests":len(captured),"external_requests":len(blocked),
                      "page_errors":len(errors)},indent=2))
if __name__=="__main__":
    main()

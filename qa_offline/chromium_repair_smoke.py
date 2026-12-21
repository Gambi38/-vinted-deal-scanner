"""Offline real-browser catalog smoke test: intercepted fixtures only."""
import asyncio
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import dashboard
import repair_mode as rm
import repair_scanner as rs
from web_catalog import WebCatalog


async def run():
    now=int(time.time())
    items=[
        {"id": 501, "title": "ThinkPad T14 Gen 2 écran cassé", "price":{"amount":"80"}, "created_at_ts":now},
        {"id": 502, "title": "ThinkPad T14 Gen 2 écran cassé ne s'allume pas", "price":{"amount":"80"}, "created_at_ts":now},
        {"id": 503, "title": "Écran pour ThinkPad T14 Gen 2", "price":{"amount":"40"}, "created_at_ts":now},
        {"id": 504, "title": "ThinkPad T14 Gen 2 écran cassé", "price":{"amount":"301"}, "created_at_ts":now},
    ]
    content="<html><body>Test local<script type='application/json'>"+json.dumps({"props":{"catalog":{"items":items}}})+"</script></body></html>"
    content=content.replace("type='application/json'", 'type="application/json"')
    cat={"regles": dict(rm.DEFAULT_RULES), "modeles":[{"nom":"ThinkPad T14 Gen 2","famille":"pc","variantes":["thinkpad t14 gen 2"],"revente_prudente":300,"pannes":[{"nom":"Écran","mots":["écran cassé"],"piece":45}]}]}
    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)
        intercepted=[]
        async def handler(route):
            intercepted.append(route.request.url)
            if route.request.url.startswith("https://www.vinted.be/catalog?"):
                await route.fulfill(status=200,content_type="text/html; charset=utf-8",body=content)
            else:
                await route.abort()
        async with WebCatalog("https://www.vinted.be", {}) as reader:
            await reader.context.route("**/*",handler)
            with patch.object(rs,"RESULTS_PATH",path/"reparations.jsonl"), patch.object(rs,"notify") as notify:
                stats=await rs.run_cycle(reader,AsyncMock(),cat,{},72,targets=[("ThinkPad T14 Gen 2 HS",())])
        assert stats["recherches_terminees"]==1 and stats["lues"]==4,stats
        assert notify.call_count==2
        with patch.object(dashboard,"DATA_DIR",path):
            rows={int(r["id"]):r for r in dashboard.read_repairs()}
        assert len(rows)==2 and rows[501]["repair_status"]==rm.AFFAIRE and rows[502]["repair_status"]==rm.A_VERIFIER,rows
        assert rows[502]["max_offer"] is None
        print("Chromium → page de test interceptée → 4 annonces fictives lues → 2 fiches dashboard : 1 affaire, 1 à vérifier; 1 accessoire et 1 hors budget écartés. Aucun accès externe.")
        assert intercepted


if __name__=="__main__":
    asyncio.run(run())


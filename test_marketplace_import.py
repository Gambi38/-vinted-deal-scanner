import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from aiohttp.test_utils import TestClient, TestServer
import dashboard

VINTED = dict(url="https://www.vinted.be/items/12345-epson", title="Projecteur Epson écran noir", price="50")
FB = dict(url="https://m.facebook.com/marketplace/item/67890/?ref=share", title="Machine à café DeLonghi en panne",
          description="La machine ne chauffe plus.", price="35,50")
BAD = dict(url="https://www.facebook.com/marketplace/search/?query=machine", title="Machine à café en panne", price=10)


class TestMarketplaceImport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        mock = patch.object(dashboard, "DATA_DIR", Path(tmp.name))
        mock.start()
        self.addCleanup(mock.stop)
        self.client = TestClient(TestServer(dashboard.create_app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, rows, save):
        r = await self.client.post("/api/repairs/import", json={"rows": rows, "save": save})
        self.assertEqual(r.status, 200, await r.text())
        return await r.json()

    async def test_preview_commit_and_idempotent_multiple_sources(self):
        rows = [VINTED, BAD, FB, {**FB, "url":"https://www.facebook.com/marketplace/item/67890/?tracking=one"}]
        r = await self.post(rows, False)
        self.assertEqual(r["saved"], 0)
        self.assertEqual([x["line"] for x in r["accepted"]], [1,3])
        self.assertEqual([x["line"] for x in r["rejected"]], [2,4])
        self.assertFalse((dashboard.DATA_DIR / "reparations_manuelles.sqlite3").exists())
        self.assertEqual((await self.post(rows, True))["saved"], 2)
        self.assertEqual((await self.post(rows, True))["saved"], 0)
        payload = await (await self.client.get("/api/overview")).json()
        self.assertEqual(len(payload["repairs"]), 2)
        self.assertTrue(payload["marketplace_import"])
        self.assertIn("https://www.facebook.com/marketplace/item/67890/", [r["url"] for r in payload["repairs"]])
        self.assertTrue(all(r["repair_status"] == "A_VERIFIER" and r["max_offer"] is None for r in payload["repairs"]))


    async def test_resale_uses_exact_sold_prices_and_server_side_purchase_price(self):
        item = {"url":"https://www.facebook.com/marketplace/item/4242/",
                "title":"Nintendo Switch OLED", "price":80,
                "description":"La Nintendo Switch OLED fonctionne parfaitement. Console complète avec dock."}
        response = await self.client.post("/api/repairs/import", json={
            "mode":"resale", "rows":[item], "save":True,
        })
        data = await response.json()
        self.assertEqual(data["saved"], 1, data)
        card_id = data["accepted"][0]["repair"]["id"]
        payload = await (await self.client.get("/api/overview")).json()
        self.assertEqual(payload["repairs"], [])
        self.assertEqual(payload["resale_candidates"][0]["source"], "resale_intake")
        identity = dict(model="Nintendo Switch OLED", platform="Switch OLED", capacity="64 Go",
                        condition="working", bundle="console avec dock")
        post = dict(identity=identity, marketplace="own", country="BE", costs_eur=20,
                    desired_margin_eur=20, mode="resale_intake", id=card_id, price=1)
        resp = await self.client.post("/api/sold-comparables/estimate", json=post)
        row = await resp.json()
        self.assertIsNone(row["discount_eur"], row)
        from sold_comparables import add_observation
        for i, price in enumerate((175,200,215,220,230)):
            add_observation(dashboard.DATA_DIR, {
                **identity, "marketplace":"own", "country":"BE", "price_eur":price,
                "source":"fixture", "reference":f"sale-{i}", "confirmed_sold":True, "currency":"EUR",
                "sold_at": (datetime.now(timezone.utc)-timedelta(days=i+1)).isoformat(),
            })
        resp = await self.client.post("/api/sold-comparables/estimate", json=post)
        row = await resp.json()
        self.assertEqual((row["usual_sold_price_eur"],row["discount_eur"],
                          row["estimated_margin_eur"],row["max_purchase_eur"]), (215,135,100,80))


if __name__ == "__main__":
    unittest.main()

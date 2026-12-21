import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

import dashboard
from sold_comparables import add_observation


IDENTITY = dict(model="Epson EH-TW7100", platform="n/a", capacity="n/a",
                condition="working", bundle="avec télécommande")
FIXTURE = dict(
    title="Projecteur Epson EH-TW7100 à réparer",
    description="L'écran est noir. Photo de l'étiquette fournie.",
    price=60, save=True,
)


class RepairEconomicsApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.data = Path(self.home.name)
        mock = patch.object(dashboard, "DATA_DIR", self.data)
        mock.start()
        self.addCleanup(mock.stop)
        self.client = TestClient(TestServer(dashboard.create_app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def sales(self, country="BE"):
        for i, price in enumerate((220, 245, 250, 260, 275)):
            sold = datetime.now(timezone.utc) - timedelta(days=6 + i)
            add_observation(self.data, {
                **IDENTITY, "marketplace": "own", "country": country,
                "price_eur": price, "confirmed_sold": True, "currency": "EUR",
                "source": "fixture interne", "reference": f"test-{country}-{i}",
                "sold_at": sold.isoformat(), "listed_at": (sold - timedelta(days=10+i)).isoformat(),
            })

    async def post(self, url, body):
        response = await self.client.post(url, json=body)
        self.assertEqual(response.status, 200, await response.text())
        return await response.json()

    async def draft(self, fixture=FIXTURE):
        row = (await self.post("/api/repairs/manual", fixture))["repair"]
        return dict(id=row["id"], identity=IDENTITY, marketplace="own", country="BE",
                    model_evidence="Photo de la plaque EH-TW7100",
                    diagnosis_evidence="Devis de réparation après diagnostic",
                    listing_confirmed=True, repair_kind="part", repair_reference="fixture-EPS",
                    repair_evidence="Référence compatible livrée en Belgique", repair_cost=31,
                    compatible=True, deliverable=True, inbound_shipping=8, buyer_protection=3,
                    resale_fees=2, labor=10, reserves=5)

    async def test_open_intake_extracts_real_listing_symptoms(self):
        for title, description, code in (
            ("DeLonghi Magnifica Evo ECAM290.21 à réparer",
             "L’eau s’écoule dans le bac à marc pendant l’utilisation.", "internal_water_path"),
            ("Bosch cityMower 18V pour pièces",
             "Tondeuse en panne. Le moteur ne démarre pas.", "motor_not_starting"),
        ):
            result = await self.post("/api/repairs/manual", {
                "title": title, "description": description, "price": 100, "save": False,
            })
            repair = result["repair"]
            self.assertEqual(repair["statut"], "A_VERIFIER")
            self.assertIn(code, {f["code"] for f in repair["enquete"]["faults"]})
            self.assertIsNone(repair["plafond"])
            self.assertFalse(result["saved"])

    async def test_unverified_inputs_have_no_ceiling(self):
        data = await self.draft()
        self.sales("FR")
        result = await self.post("/api/repairs/economics", data)
        self.assertEqual(result["status"], "A_VERIFIER")
        self.assertIsNone(result["max_offer"])
        self.assertEqual(result["sales_count"], 0)

    async def test_exact_costs_and_sales(self):
        data = await self.draft()
        self.sales()
        result = await self.post("/api/repairs/economics", {**data, "asking_price": 1})
        self.assertEqual(result["status"], "AFFAIRE")
        self.assertEqual((result["resale"], result["margin"], result["max_offer"]), (245, 126, 86))
        self.assertEqual(result["median_days_to_sell"], 12)
        for incomplete in ({"listing_confirmed": False}, {"compatible": False}, {"labor": ""},
                           {"identity": {**IDENTITY, "model": "Epson EH-TW7000"}}):
            with self.subTest(incomplete=incomplete):
                result = await self.post("/api/repairs/economics", {**data, **incomplete})
                self.assertEqual(result["status"], "A_VERIFIER")
                self.assertIsNone(result["max_offer"])

    async def test_quote_counts_labor_once(self):
        data = await self.draft()
        self.sales()
        result = await self.post("/api/repairs/economics", {
            **data, "repair_kind": "quote", "repair_cost": 41, "labor": 0,
        })
        self.assertEqual((result["status"], result["all_in"], result["max_offer"]), ("AFFAIRE", 119, 86))
        blocked = await self.post("/api/repairs/economics", {
            **data, "repair_kind": "quote", "repair_cost": 41, "labor": 0, "deliverable": False,
        })
        self.assertEqual(blocked["status"], "A_VERIFIER")

    async def test_safety_and_old_dialog(self):
        data = await self.draft({**FIXTURE, "description": "Il est tombé dans l'eau. L'écran est noir."})
        self.sales()
        result = await self.post("/api/repairs/economics", data)
        self.assertEqual(result["status"], "A_VERIFIER")
        self.assertIsNone(result["max_offer"])
        result = await self.post("/api/sold-comparables/estimate", {
            "identity": IDENTITY, "mode": "repair", "marketplace": "own", "country": "BE",
            "costs_eur": 0, "desired_margin_eur": 0,
        })
        self.assertEqual(result["conservative_resale_eur"], 245)
        self.assertIsNone(result["max_purchase_eur"])


if __name__ == "__main__":
    unittest.main()

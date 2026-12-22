import unittest

from aiohttp import web

import dashboard


class BuildCommandTests(unittest.TestCase):
    def test_watch_command_is_an_argument_list(self):
        label, argv, repeat, _ = dashboard.build_command("watch", {
            "article": "Nintendo Switch OLED", "aliases": ["switch oled"],
            "max_price": "180", "interval": "30", "duration": "60", "lots": True,
        })
        self.assertIn("watch_finder.py", argv)
        self.assertEqual(argv[argv.index("watch_finder.py") + 1], "Nintendo Switch OLED")
        self.assertIn("--lots", argv)
        self.assertEqual(argv[argv.index("--max-price") + 1], "180")
        self.assertFalse(repeat)
        self.assertIn("Switch OLED", label)

    def test_shell_characters_stay_inside_one_argument(self):
        _, argv, _, _ = dashboard.build_command("cheapest", {"article": "ps5 & del *"})
        self.assertEqual(argv[argv.index("cheapest_finder.py") + 1], "ps5 & del *")
        self.assertIn("--json", argv)

    def test_invalid_input_is_refused(self):
        for kind, params in (
            ("watch", {"article": ""}),
            ("watch", {"article": "x" * 200}),
            ("watch", {"article": "ps5", "interval": "1"}),
            ("cheapest", {"article": "ps5", "max_price": "abc"}),
            ("rm", {"article": "ps5"}),
        ):
            with self.subTest(kind=kind, params=params):
                with self.assertRaises(web.HTTPBadRequest):
                    dashboard.build_command(kind, params)

    def test_missed_manual_entry_passes_text_as_values(self):
        import missed_listings
        label, argv, _, _ = dashboard.build_command("missed", {
            "lien": "https://www.vinted.be/items/11252913752-ps5", "note": "-x",
            "titre": "Elden Ring PS5", "prix": "10", "description": "--prix 1 ; pas de boîte",
            "etat": "Très bon état"})
        self.assertIn("saisie manuelle", label)
        script_args = argv[argv.index("missed_listings.py") + 1:]
        self.assertIn("--description=--prix 1 ; pas de boîte", script_args)
        # Le script relit bien ces valeurs, même celles qui commencent par « - ».
        parsed = {}
        original = missed_listings.manual_details
        missed_listings.manual_details = lambda *a: parsed.setdefault("args", a) and None
        try:
            import unittest.mock
            with unittest.mock.patch.object(missed_listings, "diagnose", side_effect=SystemExit(0)):
                with self.assertRaises(SystemExit):
                    missed_listings.main(script_args)
        finally:
            missed_listings.manual_details = original
        self.assertEqual(parsed["args"], ("Elden Ring PS5", 10.0, "--prix 1 ; pas de boîte", "Très bon état"))

    def test_missed_manual_entry_needs_a_price(self):
        with self.assertRaises(web.HTTPBadRequest):
            dashboard.build_command("missed", {"lien": "https://www.vinted.be/items/11252913752",
                                               "titre": "Elden Ring PS5"})

    def test_scan_loop(self):
        label, argv, repeat, pause = dashboard.build_command("scan", {"loop": True, "pause": 90})
        self.assertIn("vinted_api_light.py", argv)
        self.assertTrue(repeat)
        self.assertEqual(pause, 90)


class RepairCatalogValidationTests(unittest.TestCase):
    def test_form_values_are_cleaned(self):
        clean = dashboard.clean_repair_catalog({
            "regles": {"achat_max": "300", "marge_min": 100},
            "modeles": [{
                "nom": "  PS5  ", "variantes": "ps5, playstation 5, ps5",
                "exclure": ["digital"], "revente_prudente": "350",
                "pannes": [
                    {"nom": "Lecteur", "mots": "lecteur hs, lezer kapot", "piece": "70,5"},
                    {"nom": "", "mots": "vide", "piece": 1},
                ],
            }],
        })
        model = clean["modeles"][0]
        self.assertEqual(model["nom"], "PS5")
        self.assertEqual(model["variantes"], ["ps5", "playstation 5"])
        self.assertEqual(model["revente_prudente"], 350)
        self.assertEqual(model["pannes"], [{"nom": "Lecteur", "mots": ["lecteur hs", "lezer kapot"],
                                            "composants": [], "piece": 70.5}])
        self.assertEqual(clean["regles"]["achat_max"], 300)

    def test_bad_values_are_refused(self):
        for data in (
            {"modeles": [{"nom": "", "variantes": ["ps5"]}]},
            {"modeles": [{"nom": "PS5", "variantes": []}]},
            {"modeles": [{"nom": "PS5", "variantes": ["ps5"], "revente_prudente": "abc"}]},
            {"modeles": [{"nom": "PS5", "variantes": ["ps5"], "revente_prudente": -5}]},
        ):
            with self.subTest(data=data):
                with self.assertRaises(web.HTTPBadRequest):
                    dashboard.clean_repair_catalog(data)

    def test_repair_job_commands(self):
        _, argv, _, _ = dashboard.build_command("repair", {})
        self.assertIn("--once", argv)
        label, argv, _, _ = dashboard.build_command("repair", {"loop": True, "interval": 600})
        self.assertEqual(argv[argv.index("--interval") + 1], "600")


class AutostartTests(unittest.IsolatedAsyncioTestCase):
    async def test_autostart_launches_a_continuous_scanner(self):
        started = []

        class FakeJobs:
            jobs = {}

            def start(self, kind, params):
                started.append((kind, params))

        app = dashboard.create_app(autostart=True)
        app["jobs"] = FakeJobs()
        for hook in app.on_startup:
            await hook(app)
        self.assertEqual(started, [("scan", {"loop": True})])

    def test_discreet_mode_pauses_come_from_config(self):
        import json
        cfg = json.loads(dashboard.CONFIG_PATH.read_text(encoding="utf-8"))
        _, _, repeat, pause = dashboard.build_command("scan", {"loop": True})
        self.assertTrue(repeat)
        self.assertEqual(pause, float(cfg["scan_pause_seconds"]))
        _, argv, _, _ = dashboard.build_command("repair", {"loop": True})
        self.assertEqual(float(argv[argv.index("--interval") + 1]), float(cfg["repair_pause_seconds"]))
        # Un choix explicite reste possible.
        self.assertEqual(dashboard.build_command("scan", {"loop": True, "pause": 120})[3], 120)

    async def test_no_autostart_by_default_or_in_review_mode(self):
        for app in (dashboard.create_app(), dashboard.create_app(autostart=True, review_only=True)):
            started = []
            app["jobs"] = type("J", (), {"jobs": {}, "start": lambda self, k, p: started.append(k)})()
            for hook in app.on_startup:
                await hook(app)
            self.assertEqual(started, [])


class BlockedRetryTests(unittest.IsolatedAsyncioTestCase):
    async def run_job(self, script):
        import asyncio
        import sys
        manager = dashboard.JobManager()
        job = dashboard.Job("scan", "test", [sys.executable, "-c", script], repeat=True, pause=1)
        original = dashboard.BLOCKED_RETRY_SECONDS
        dashboard.BLOCKED_RETRY_SECONDS = 2
        try:
            task = asyncio.create_task(manager._run(job))
            for _ in range(100):
                await asyncio.sleep(0.05)
                if any("relance" in t or "nouvel essai" in t for _, t in job.lines):
                    break
            manager.stop(job)
            await asyncio.wait_for(task, 10)
        finally:
            dashboard.BLOCKED_RETRY_SECONDS = original
        return job

    async def test_http_403_waits_long_and_is_reported(self):
        job = await self.run_job(
            "import sys; print('CatalogUnavailable: Accès web refusé (HTTP 403).'); sys.exit(1)")
        self.assertTrue(any("HTTP 403" in t and "nouvel essai" in t for _, t in job.lines))
        self.assertIsNotNone(job.blocked_since)
        self.assertEqual(job.blocked_count, 1)
        self.assertIn("blocked_count", job.to_dict())
        self.assertIn("next_run_at", job.to_dict())

    def test_blocked_wait_doubles_up_to_six_hours(self):
        waits = [dashboard.blocked_wait_seconds(n) for n in range(1, 6)]
        self.assertEqual(waits, [3600, 7200, 14400, 21600, 21600])
        self.assertEqual(dashboard.format_wait(3600), "1 h")
        self.assertEqual(dashboard.format_wait(5400), "1 h 30")
        self.assertEqual(dashboard.format_wait(600), "10 min")

    async def test_other_failures_keep_the_short_backoff(self):
        job = await self.run_job("import sys; print('HTTP 429'); sys.exit(1)")
        self.assertTrue(any("relance dans" in t for _, t in job.lines))
        self.assertIsNone(job.blocked_since)


class FileCacheTests(unittest.TestCase):
    def test_rebuilds_only_when_file_changes(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.csv"
            path.write_text("1", encoding="utf-8")
            calls = []
            build = lambda: calls.append(1) or len(calls)  # noqa: E731
            self.assertEqual(dashboard.cached_by_mtime("t", [path], build), 1)
            self.assertEqual(dashboard.cached_by_mtime("t", [path], build), 1)
            path.write_text("22", encoding="utf-8")
            os.utime(path, ns=(1, 10**18))
            self.assertEqual(dashboard.cached_by_mtime("t", [path], build), 2)


class MobileAccessTests(unittest.IsolatedAsyncioTestCase):
    TOKEN = "code-secret-de-test-1234"

    async def call(self, path="/", remote="192.168.1.20", cookies=None):
        from aiohttp.test_utils import make_mocked_request
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in (cookies or {}).items())}
        request = make_mocked_request("GET", path, headers=headers).clone(remote=remote)
        guard = dashboard.make_token_guard(self.TOKEN)

        async def handler(_request):
            return web.Response(text="ok")
        try:
            return await guard(request, handler)
        except web.HTTPException as exc:
            return exc

    async def test_pc_needs_no_code(self):
        self.assertEqual((await self.call(remote="127.0.0.1")).status, 200)

    async def test_phone_without_code_is_refused(self):
        self.assertEqual((await self.call()).status, 401)
        self.assertEqual((await self.call(cookies={dashboard.TOKEN_COOKIE: "faux"})).status, 401)
        self.assertEqual((await self.call("/?code=faux")).status, 401)

    async def test_code_link_sets_cookie_then_cookie_is_enough(self):
        response = await self.call(f"/?code={self.TOKEN}")
        self.assertEqual(response.status, 302)
        self.assertEqual(response.cookies[dashboard.TOKEN_COOKIE].value, self.TOKEN)
        ok = await self.call(cookies={dashboard.TOKEN_COOKIE: self.TOKEN})
        self.assertEqual(ok.status, 200)


if __name__ == "__main__":
    unittest.main()

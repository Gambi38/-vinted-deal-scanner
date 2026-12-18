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

    def test_scan_loop(self):
        label, argv, repeat, pause = dashboard.build_command("scan", {"loop": True, "pause": 90})
        self.assertIn("vinted_api_light.py", argv)
        self.assertTrue(repeat)
        self.assertEqual(pause, 90)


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


if __name__ == "__main__":
    unittest.main()

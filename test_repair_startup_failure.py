import asyncio
import unittest
from unittest.mock import patch
import repair_scanner as rs
from dashboard import Job

class RepairStartupFailureTest(unittest.TestCase):
    def test_oneshot_missing_chromium_has_error_exit(self):
        class BrokenBrowser:
            def __init__(self,*args,**kwargs): pass
            async def __aenter__(self):
                raise rs.CatalogUnavailable("Chromium Playwright absent")
            async def __aexit__(self,*args): pass
        with patch.object(rs,"WebCatalog",BrokenBrowser), patch.object(rs,"load_seen",return_value={}), patch.object(rs,"save_seen"):
            with self.assertLogs(rs.LOG,level="ERROR") as logs:
                self.assertEqual(rs.main(["--once"]),1)
        self.assertIn("Chromium Playwright absent", " ".join(logs.output))

    def test_dashboard_detects_failed_browser_even_when_last_line_is_backoff(self):
        j=Job("repair","Repair",[])
        j.log("Chromium Playwright absent")
        j.log("Prochain passage dans 605 s")
        self.assertTrue(j.to_dict()["browser_failed"])
        j.log("Cycle | 219 annonces lues")
        self.assertFalse(j.to_dict()["browser_failed"])


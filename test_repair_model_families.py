import unittest
from aiohttp import web
import dashboard
import repair_mode as rm
from repair_scanner import plan_targets, rotate_targets
from web_catalog import CATEGORY_CONSOLES

class RepairFamiliesTest(unittest.TestCase):
    def setUp(self):
        self.catalog={"regles": dict(rm.DEFAULT_RULES), "modeles":[
          {"nom":"Switch OLED","variantes":["switch oled"],"recherches":["switch oled hs","switch oled defect"]},
          {"nom":"ThinkPad T14 Gen 2","famille":"pc","variantes":["thinkpad t14 gen 2"],"recherches":["t14 gen 2 hs","t14 gen 2 defect"],
           "verification":"Tester via HDMI.", "revente_prudente":300,
           "pannes":[{"nom":"Écran","mots":["écran cassé"],"piece":45}]},
        ]}

    def test_routing_is_interleaved_and_only_console_query_has_console_category(self):
        targets=plan_targets(self.catalog)
        self.assertEqual(targets,[("switch oled hs",(CATEGORY_CONSOLES,)),("t14 gen 2 hs",()),
          ("switch oled defect",(CATEGORY_CONSOLES,)),("t14 gen 2 defect",())])
        self.assertEqual(plan_targets(self.catalog,"pc"),[targets[1],targets[3]])
        self.assertEqual(rotate_targets(targets,3,2),[targets[3],targets[0]])
        self.assertEqual(len(rotate_targets(targets*10,3)),16)

    def test_family_and_checks_survive_catalog_save(self):
        saved=dashboard.clean_repair_catalog(self.catalog)
        self.assertEqual(saved["modeles"][1]["famille"],"pc")
        self.assertEqual(saved["modeles"][1]["verification"],"Tester via HDMI.")
        _,args,_,_=dashboard.build_command("repair",{"family":"pc"})
        self.assertEqual(args[-3:],["--family","pc","--once"])
        with self.assertRaises(web.HTTPBadRequest):
            dashboard.build_command("repair",{"family":"inconnue"})

    def test_modular_fault_vs_board_liquid_and_accessory_only(self):
        good=rm.evaluate("ThinkPad T14 Gen 2 écran cassé",70,self.catalog)
        self.assertEqual(good["statut"],rm.AFFAIRE)
        self.assertEqual(good["famille"],"pc")
        self.assertEqual(good["verification"],"Tester via HDMI.")
        for title in ("ThinkPad T14 Gen 2 écran cassé ne s'allume pas",
                      "ThinkPad T14 Gen 2 écran cassé water damage"):
            row=rm.evaluate(title,70,self.catalog)
            self.assertEqual(row["statut"],rm.A_VERIFIER)
            self.assertIsNone(row["plafond"])
        self.assertIsNone(rm.evaluate("Écran pour ThinkPad T14 Gen 2 cassé",70,self.catalog))


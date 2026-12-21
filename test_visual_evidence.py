import json
import unittest
from visual_evidence import attach_visual_evidence

class VisualEvidenceTests(unittest.TestCase):
    def test_conflict_demotes_and_does_not_price_as_other_version(self):
        x = dict(product_type="GAME", model="Zelda Breath of the Wild Switch", title="Zelda", photo_ocr_status="ok", photo_ocr_models=["Wii U"], margin_low=33, max_offer=20)
        self.assertTrue(attach_visual_evidence(x))
        self.assertEqual(x["statut"], "A_VERIFIER")
        self.assertIsNone(x["margin_low"])
        self.assertIsNone(x["max_offer"])
        self.assertTrue(x["_lead"])
        self.assertEqual(json.loads(x["analyse"])["photo"]["models"], ["Wii U"])

    def test_photo_cannot_promote_a_lot_or_unproven_model(self):
        x = dict(product_type="GAME", model="", title="Lot de 8 Jeux", photo_ocr_status="ok", photo_ocr_models=["Nintendo Switch"])
        self.assertFalse(attach_visual_evidence(x))
        self.assertEqual(x["model"], "")
        self.assertNotIn("statut", x)

"""Fixtures OCR locales : aucune image, requête ou identifiant d'annonces externes."""

import asyncio
import importlib.util
import io
import os
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from photo_condition import PhotoConditionAnalyzer, enrich_rows_with_photos
from photo_text import PhotoTextEvidence, model_labels_in_text


def fixture(label="", angle=0):
    """Photo synthétique d'une étiquette: décor, contraste, compression et biais."""
    img = Image.new("RGB", (880, 480), "#393a3d")
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((40, 90, 842, 390), radius=16, fill="#e1e2d9")
    try:
        font = ImageFont.truetype("arial.ttf", 62)
    except OSError:
        font = ImageFont.load_default(size=62)
    if label:
        d.text((80, 190), label, font=font, fill="#1c1e19")
    if angle:
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC,
                         expand=True, fillcolor="#393a3d")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=78)
    return out.getvalue()


class _Body:
    def __init__(self, value):
        self.value = value

    async def iter_chunked(self, size):
        for start in range(0, len(self.value), size):
            yield self.value[start:start + size]


class _Response:
    status = 200
    headers = {}

    def __init__(self, value):
        self.content = _Body(value)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass


class _FixtureSession:
    def __init__(self, photos):
        self.photos = photos

    def get(self, url, *, timeout):
        return _Response(self.photos[url])


class PhotoEvidenceTests(unittest.TestCase):
    def test_exact_model_identifiers_do_not_guess_similar_ones(self):
        self.assertEqual(model_labels_in_text("Sony Alpha A6001; 6000 EUR"), ())
        self.assertEqual(model_labels_in_text("Sony ILCE-6000\nSony A6000"), ("Sony Alpha A6000",))
        self.assertEqual(model_labels_in_text("Nintendo Switch OLED • iPhone 15 Pro Max"),
                         ("Nintendo Switch OLED", "iPhone 15 Pro Max"))
        self.assertEqual(model_labels_in_text("Nintendo WII-U et Nintendo Wii"),
                         ("Nintendo Wii U", "Nintendo Wii"))
        self.assertEqual(model_labels_in_text("WiiU"), ("Nintendo Wii U",))

    def test_quality_works_without_onnx_or_ocr(self):
        info = PhotoConditionAnalyzer(ocr_enabled=False).analyze_bytes(fixture())
        self.assertEqual(info["status"], "ok")
        self.assertEqual(info["ocr_status"], "disabled")
        self.assertEqual(info["ocr_models"], [])
        self.assertEqual(info["condition"], "unknown")
        self.assertFalse(info["model_used"])

    def test_separate_ocr_and_onnx_state_failures(self):
        cls = PhotoConditionAnalyzer(ocr_enabled=True)
        cls.onnx_session = object()
        with patch.object(cls, "_onnx_predict", side_effect=ValueError("test")):
            with patch("photo_condition.recognize_photo_text", return_value=PhotoTextEvidence(
                    "ok", ("Xbox Series S",), "fr-FR")):
                info = cls.analyze_bytes(fixture("Xbox Series S"))
        self.assertEqual(info["status"], "ok")
        self.assertEqual(info["model_status"], "error")
        self.assertFalse(info["model_used"])
        self.assertEqual(info["condition"], "unknown")
        self.assertEqual(info["ocr_models"], ["Xbox Series S"])

    def test_large_chunked_payload_not_decoded(self):
        cls = PhotoConditionAnalyzer(max_download_bytes=100_000, ocr_enabled=False)
        session = _FixtureSession({"fixture": b"x" * 100_001})
        info = asyncio.run(cls.analyze_url(session, "fixture"))
        self.assertEqual(info["status"], "invalid")
        self.assertIn("photo trop volumineuse", info["risks"])

    def test_only_confirmed_damage_penalized_not_good_quality_flags(self):
        class FixtureAnalyzer(PhotoConditionAnalyzer):
            async def analyze_url(self, session, url, timeout_seconds):
                return {"status": "ok", "model_used": True, "confidence": .99,
                        "condition": "good" if url == "g" else "damaged",
                        "risks": ["photo sombre"], "ocr_status": "no_text"}

        rows = [{"image_url": "g"}, {"image_url": "d"}]
        observed = asyncio.run(enrich_rows_with_photos(rows, None, FixtureAnalyzer()))
        self.assertEqual(observed["analysed"], 2)
        self.assertNotIn("photo_condition_penalty", rows[0])
        self.assertEqual(rows[1]["photo_condition_penalty"], 100)

    @unittest.skipUnless(os.name == "nt", "OCR WinRT disponible uniquement sous Windows")
    def test_real_windows_ocr_from_fixture_to_scanner_row(self):
        try:
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.graphics.imaging import BitmapDecoder
        except (ImportError, OSError):
            self.skipTest("Installer les dépendances OCR Windows optionnelles")
        if not OcrEngine.available_recognizer_languages:
            self.skipTest("Windows n'a pas de module de langue OCR")
        rows = [{"image_url": n} for n in ("sony", "switch", "wii-u", "text", "blank", "invalid")]
        session = _FixtureSession({
            "sony": fixture("Sony Alpha A6000"),
            "switch": fixture("Nintendo Switch OLED", angle=5),
            "wii-u": fixture("Nintendo Wii U", angle=-4),
            "text": fixture("Appareil photo et objectif"),
            "blank": fixture(),
            "invalid": b"not pixels",
        })
        result = asyncio.run(enrich_rows_with_photos(
            rows, session, PhotoConditionAnalyzer(), max_images=6, concurrency=2,
        ))
        self.assertEqual(result["analysed"], 5)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["ocr_identified"], 3)
        self.assertEqual(rows[0]["photo_ocr_models"], ["Sony Alpha A6000"])
        self.assertEqual(rows[1]["photo_ocr_models"], ["Nintendo Switch OLED"])
        self.assertEqual(rows[2]["photo_ocr_models"], ["Nintendo Wii U"])
        self.assertEqual(rows[3]["photo_ocr_models"], [])
        self.assertEqual(rows[3]["photo_ocr_status"], "ok")
        self.assertEqual(rows[4]["photo_ocr_status"], "no_text")
        for row in rows:
            self.assertEqual(row["photo_condition"], "unknown")
            self.assertNotIn("photo_ocr_text", row)
            self.assertNotIn("photo_condition_penalty", row)


if __name__ == "__main__":
    unittest.main()

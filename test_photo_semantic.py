import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from photo_semantic import analyze_photo


def fixture(kind):
    """Locally drawn controlled observations, not photographs or accuracy data."""
    im = Image.new("RGB", (432, 288), "#faf2e2")
    d = ImageDraw.Draw(im)
    if kind == "device":
        d.rounded_rectangle((123, 32, 309, 256), radius=20, fill="#192b3a")
        d.rounded_rectangle((132, 47, 300, 240), radius=10, fill="#519ade")
        d.rectangle((198, 49, 234, 56), fill="black")
        d.ellipse((198, 216, 225, 233), fill="#a5d9fa")
        d.rectangle((133, 129, 299, 165), fill="#9fd9f6")
    elif kind == "box":
        d.polygon([(76, 80), (255, 58), (350, 124), (170, 147)], fill="#efcb9e", outline="#5c3923", width=5)
        d.polygon([(76, 80), (170, 147), (170, 238), (76, 175)], fill="#c8905b", outline="#5c3923", width=5)
        d.polygon([(170, 147), (350, 124), (350, 216), (170, 238)], fill="#bd946d", outline="#5c3923", width=5)
        d.line([(120, 115), (302, 91)], fill="#5c3923", width=7)
        d.text((203, 169), "SHIPPING BOX", fill="#302110")
    elif kind == "accessory":
        d.arc((113, 56, 330, 242), 25, 300, fill="#192b3a", width=15)
        d.rounded_rectangle((257, 46, 294, 80), radius=4, fill="#192b3a")
        d.rectangle((264, 31, 287, 47), fill="#7f8790")
        d.rounded_rectangle((328, 157, 359, 198), radius=4, fill="#192b3a")
        d.rectangle((359, 164, 382, 190), fill="#7f8790")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class FakeServer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.server.requests.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self.send_response(self.server.code)
        if self.server.code == 302:
            self.send_header("Location", "https://example.invalid/")
        self.end_headers()
        if self.server.code == 200:
            self.wfile.write(self.server.reply)


def answer(content=None, *, finish="stop"):
    if content is None:
        content = '{"kind":"box","evidence":["Emballage visible"],"uncertainty":"Contenu non visible."}'
    return json.dumps({"choices": [{"finish_reason": finish, "message": {"content": content}}]}).encode()


class LocalTransportTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
        self.server.reply = answer()
        self.server.code = 200
        self.server.requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def analyze(self, raw=None, **kw):
        return analyze_photo(raw if raw is not None else fixture("box"),
                             model="vinted-photo-qwen", port=self.server.server_port, **kw)

    def test_real_local_http_roundtrip(self):
        result = self.analyze()
        self.assertEqual((result["status"], result["kind"]), ("ok", "box"))
        self.assertEqual(result["evidence"], ["Emballage visible"])
        path, payload = self.server.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertNotIn("tools", payload)
        url = payload["messages"][0]["content"][1]["image_url"]["url"]
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))
        with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertFalse(image.getexif())

    def test_invalid_images_and_redirect(self):
        self.assertEqual(self.analyze(b"not an image")["status"], "invalid_image")
        self.assertEqual(self.analyze("https://example.invalid/image.jpg")["status"], "invalid_image")
        self.assertFalse(self.server.requests)
        self.server.code = 302
        self.assertEqual(self.analyze()["status"], "server_error")
        self.assertEqual(len(self.server.requests), 1)

    def test_malformed_or_truncated_response_cannot_make_claim(self):
        self.server.reply = answer(finish="length")
        self.assertEqual(self.analyze()["status"], "invalid_response")
        self.server.reply = answer('{"kind":"device","evidence":[],"uncertainty":"n/a"}')
        result = self.analyze()
        self.assertEqual((result["status"], result["kind"]), ("invalid_response", "unknown"))

    def test_timeout_and_single_active_request(self):
        def slow(*args):
            time.sleep(0.35)
            return "ok", answer()
        with patch("photo_semantic._request", side_effect=slow):
            result = self.analyze(timeout=0.1)
            self.assertEqual(result["status"], "timeout")
            self.assertLess(result["elapsed_ms"], 250)
            self.assertEqual(self.analyze()["status"], "busy")
            time.sleep(0.4)

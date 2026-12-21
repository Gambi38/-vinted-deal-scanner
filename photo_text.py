"""OCR de textes visibles, local à Windows, sans réseau ni export du texte brut."""

from __future__ import annotations

import asyncio
import io
import re
from dataclasses import dataclass

# Modèles explicites seulement. Une mention peut figurer sur une boîte ou un
# accessoire : les correspondances ne sont jamais une preuve d'identité.
_PATTERNS = [
    (r'\bsony\s+(?:alpha\s+)?a\s*(6000|6100|6300|6400|6500|6600|6700)\b|\bilce\s*(6000|6100|6300|6400|6500|6600|6700)\b',
     lambda m: "Sony Alpha A" + (m[1] or m[2])),
    (r'\bdji\s+(?:osmo\s+)?pocket\s*(2|3)\b', lambda m: "DJI Osmo Pocket " + m[1]),
    (r'\bgopro\s+hero\s*(8|9|10|11|12|13)\b(?:\s+(black))?',
     lambda m: "GoPro HERO" + m[1] + (" Black" if m[2] else "")),
    (r'\b(?:sony\s+)?(?:play\s*station|ps)\s*(4|5)\b(?:\s+(slim|pro|digital))?',
     lambda m: "PlayStation " + m[1] + (" " + m[2].title() if m[2] else "")),
    (r'\bxbox\s+series\s+([xs])\b', lambda m: "Xbox Series " + m[1].upper()),
    (r'\b(?:nintendo\s+)?wii(?:\s*(u|mini))?\b',
     lambda m: "Nintendo Wii" + (" U" if m[1] == "u" else " Mini" if m[1] == "mini" else "")),
    (r'\bnintendo\s+switch\b(?:\s+(oled|lite|2))?', lambda m: "Nintendo Switch" + (" " + m[1].upper() if m[1] == "oled" else " " + m[1].title() if m[1] else "")),
    (r'\biphone\s*(1[1-7])\b(?:\s+(pro\s+max|pro|plus|mini|e)\b)?',
     lambda m: "iPhone " + m[1] + (" " + m[2].title() if m[2] else "")),
    (r'\bmacbook\s+(air|pro)\s+(m[1-5])\b(?:\s+(pro|max)\b)?',
     lambda m: "MacBook " + m[1].title() + " " + m[2].upper() + (" " + m[3].title() if m[3] else "")),
    (r'\b(?:geforce\s+)?(gtx|rtx)\s*(\d{4})\b(?:\s+(ti|super))?(?:\s+(super))?',
     lambda m: "GeForce " + m[1].upper() + " " + m[2] + (" " + m[3].title() if m[3] else "") + (" Super" if m[4] else "")),
    (r'\b(?:radeon\s+)?rx\s*(\d{4})\b(?:\s+(xtx|xt|gre))?',
     lambda m: "Radeon RX " + m[1] + (" " + m[2].upper() if m[2] else "")),
    (r'\b(?:shure\s+)?mv\s*([67])\b', lambda m: "Shure MV" + m[1]),
    (r'\b(?:lenovo\s+)?thinkpad\s+(t14|t480|t490|x1\s+carbon)\b',
     lambda m: "Lenovo ThinkPad " + m[1].upper().replace("CARBON", "Carbon")),
]
_PATTERNS = tuple((re.compile(p), display) for p, display in _PATTERNS)


@dataclass(frozen=True)
class PhotoTextEvidence:
    status: str
    models: tuple[str, ...] = ()
    language: str | None = None


def model_labels_in_text(text: str) -> tuple[str, ...]:
    """Renvoie uniquement des mentions complètes reconnues, jamais du texte libre."""
    normalized = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold())
    found = sorted(
        (match.start(), display(match))
        for pattern, display in _PATTERNS
        for match in pattern.finditer(normalized)
    )
    return tuple(dict.fromkeys(label for _, label in found))[:6]


class NoOcrLanguage(RuntimeError):
    pass


async def _read_windows_ocr(image):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        for language in OcrEngine.available_recognizer_languages:
            engine = OcrEngine.try_create_from_language(language)
            if engine is not None:
                break
    if engine is None:
        raise NoOcrLanguage()
    # Do not keep full seller pixels in another buffer. No disk file/network.
    bitmap = image.copy()
    limit = min(int(OcrEngine.max_image_dimension), 2000)
    bitmap.thumbnail((limit, limit))
    buffer = io.BytesIO()
    bitmap.save(buffer, format="PNG")
    with InMemoryRandomAccessStream() as stream:
        writer = DataWriter(stream)
        writer.write_bytes(buffer.getvalue())
        await writer.store_async()
        await writer.flush_async()
        writer.detach_stream()
        writer.close()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        with await decoder.get_software_bitmap_async() as pixels:
            result = await engine.recognize_async(pixels)
    return result.text or "", engine.recognizer_language.language_tag


def recognize_photo_text(image) -> PhotoTextEvidence:
    """Interface synchrone destinée au worker photo (analyse exécutée hors event loop)."""
    try:
        # analyze_url exécute ce travail dans un thread. Évite un await oublié
        # si un autre appelant invoque ce code synchrone depuis une event loop.
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        return PhotoTextEvidence("error")
    try:
        text, language = asyncio.run(_read_windows_ocr(image))
    except (ImportError, OSError, NoOcrLanguage):
        return PhotoTextEvidence("unavailable")
    except (RuntimeError, ValueError, TypeError, AttributeError):
        return PhotoTextEvidence("error")
    if not text.strip():
        return PhotoTextEvidence("no_text", language=language)
    return PhotoTextEvidence("ok", model_labels_in_text(text), language)

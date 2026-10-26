"""An explicit bounded installed-engine self-check using generated pixels only."""

import hashlib
import io
import time
from types import SimpleNamespace
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont

from .local import LocalOCR
from .ocr import OcrAttempt, OcrInput


def self_check(root=None, *, check_stop=lambda: None):
    adapter = LocalOCR(root)
    image = Image.new("RGB", (640, 160), "white")
    font = ImageFont.truetype(str(adapter.root / "font.otf"), 32)
    ImageDraw.Draw(image).text((20, 35), "UltraKB CPU 42", font=font, fill="black")
    target = io.BytesIO()
    image.save(target, "PNG")
    pixels = target.getvalue()
    deadline = time.monotonic() + 30

    def check():
        check_stop()
        if time.monotonic() >= deadline:
            raise TimeoutError("CPU self-check exceeded its fixed deadline")

    runtime = SimpleNamespace(
        check=check, remaining_seconds=lambda: max(0, deadline - time.monotonic())
    )
    attempt = OcrAttempt(uuid4().hex, uuid4().hex, 1, runtime)
    result = adapter(OcrInput(pixels, hashlib.sha256(pixels).hexdigest(), 640, 160), attempt)
    if "42" not in result.text or "ultrakb" not in result.text.lower().replace(" ", ""):
        raise ValueError("The installed CPU profile did not pass its generated-pixel self-check")
    return {
        "profile_id": result.profile.profile_id,
        "text": result.text,
        "elapsed_seconds": 30 - runtime.remaining_seconds(),
        "input_digest": hashlib.sha256(pixels).hexdigest(),
        "capture_digest": hashlib.sha256(result.raw).hexdigest(),
    }

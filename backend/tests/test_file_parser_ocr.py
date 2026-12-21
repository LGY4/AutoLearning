from __future__ import annotations

import io
import os

import pytest

from app.services.file_parser import parse_uploaded_file


def _make_png(text: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    candidates = [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    font_path = next((c for c in candidates if os.path.exists(c)), None)
    if not font_path:
        pytest.skip("no font available for OCR test")
    img = Image.new("RGB", (760, 160), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), text, fill="black", font=ImageFont.truetype(font_path, 56))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_ocr_image_parse() -> None:
    pytest.importorskip("rapidocr_onnxruntime")
    data = _make_png("QUICKSORT 2026")
    out = parse_uploaded_file("note.png", data)
    assert "QUICK" in out.upper()

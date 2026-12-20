from __future__ import annotations

import pytest

from app.services.file_parser import parse_pdf_bytes


def test_parse_pdf_text() -> None:
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "QUICKSORT PDF TEST")
    data = doc.tobytes()
    doc.close()
    out = parse_pdf_bytes(data)
    assert "QUICKSORT" in out.upper()

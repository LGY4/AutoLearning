"""Shared font helpers: robust CJK font resolution for PIL rendering."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

_CJK_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
]
_BOLD_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyhbd.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]
_FALLBACK_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


@lru_cache(maxsize=4)
def find_cjk_font(bold: bool = False) -> Optional[str]:
    candidates = (_BOLD_FONT_CANDIDATES if bold else []) + _CJK_FONT_CANDIDATES
    for cand in candidates:
        if Path(cand).exists():
            return cand
    return None


def load_font(size: int, bold: bool = False):
    """Return a PIL font with CJK glyph support (falls back gracefully)."""
    from PIL import ImageFont

    path = find_cjk_font(bold=bold)
    if path:
        try:
            return ImageFont.truetype(path, size, index=0)
        except Exception:
            pass
    for cand in _FALLBACK_FONT_CANDIDATES:
        if Path(cand).exists():
            try:
                return ImageFont.truetype(cand, size)
            except Exception:
                continue
    return ImageFont.load_default()

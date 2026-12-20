from __future__ import annotations

from app.services.font_utils import load_font
from app.services.video_pipeline_service import _render_scene_slide


def test_load_font_cjk() -> None:
    font = load_font(24)
    assert font is not None


def test_render_scene_slide(tmp_path) -> None:
    out = tmp_path / "slide.png"
    _render_scene_slide(
        {
            "title": "快速排序的分区过程",
            "narration": "快速排序采用分治思想。先选基准，再分区。最后递归处理左右两部分。",
        },
        0,
        5,
        "快速排序",
        "数据结构",
        "cartoon",
        str(out),
    )
    assert out.exists()
    assert out.stat().st_size > 5000
    from PIL import Image

    with Image.open(out) as img:
        assert img.size == (1280, 720)

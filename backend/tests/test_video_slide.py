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


def test_dh_fallback_reuses_slide_pipeline(monkeypatch, tmp_path) -> None:
    import wave
    from pathlib import Path

    import app.services.dh_video_fallback as dh

    monkeypatch.setattr(dh, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(dh, "_expand_script", lambda text, kp: [
        {"title": "栈的概念", "narration": "栈是一种后进先出的数据结构。只允许在栈顶操作。"},
        {"title": "栈的应用", "narration": "函数调用与表达式求值都使用栈。"},
    ])

    def fake_tts(text, voice, output_path):
        with wave.open(output_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 8000)
        return 1.0

    monkeypatch.setattr(dh, "_generate_tts", fake_tts)

    result = dh.generate_fallback_video("栈知识讲解", "栈")
    video_path = Path(result["video_path"])
    assert video_path.exists() and video_path.stat().st_size > 1000
    assert result["cover_path"] and Path(result["cover_path"]).exists()
    assert result["metadata"]["num_scenes"] == 2

    from PIL import Image

    with Image.open(result["cover_path"]) as img:
        px = img.convert("RGB").getpixel((1185, 505))
    assert sum(px) > 200, f"avatar badge missing from frame (pixel={px})"

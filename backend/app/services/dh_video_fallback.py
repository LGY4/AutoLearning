"""Fallback digital human video generation.

When Xfyun API is unavailable, generates teaching videos with the same
deterministic courseware-slide pipeline as classic videos (shared with
video_pipeline_service): LLM script expansion → CJK slide render → local TTS →
FFmpeg assembly, plus a small avatar overlay to keep the "digital human" feel.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path
from typing import Callable, Optional

from app.services.video_pipeline_service import (
    FRAME_H,
    FRAME_W,
    OUTPUT_DIR,
    _compose_frame,
    _concat_segments,
    _find_ffmpeg,
    _generate_tts,
    _make_segment,
    _probe_duration,
    _render_scene_slide,
)

logger = logging.getLogger(__name__)

_AVATAR_DIR = Path(__file__).resolve().parents[1] / "assets" / "avatars"
_DEFAULT_AVATAR = _AVATAR_DIR / "default_avatar.png"
_VOICE = "zh-CN-YunjianNeural"


# ── Script expansion via LLM ──

def _expand_script(text: str, knowledge_point: str) -> list[dict]:
    """Use LLM to expand text into scene-based script.

    Returns list of {title, narration, image_prompt, duration_hint}.
    Falls back to simple splitting if LLM unavailable.
    """
    try:
        from app.services.model_gateway import generate_json

        prompt = f"""你是教学视频分镜脚本生成器。根据以下内容，生成 3-5 个场景的教学视频脚本。

主题：{knowledge_point or text[:30]}
内容：{text}

返回严格 JSON：
{{
  "scenes": [
    {{
      "title": "场景小标题（10字以内）",
      "narration": "讲解旁白（口语化，适合朗读，50-100字）",
      "image_prompt": "English image prompt for AI illustration of this scene",
      "duration_hint": 8
    }}
  ]
}}

规则：
1. 第1个场景引入主题，中间讲解核心概念，最后总结
2. narration 口语化，适合 TTS 朗读
3. title 用中文，概括本场景要点
4. duration_hint 为建议秒数（5-15）"""

        result = generate_json(prompt, required_keys=["scenes"])
        scenes = result.get("scenes", [])
        if scenes and isinstance(scenes[0], dict):
            return scenes
    except Exception:
        logger.warning("LLM script expansion failed, using simple split", exc_info=True)

    sentences = re.split(r'(?<=[。！？.!?])\s*', text.strip())
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences:
        sentences = [text]

    scenes = []
    for i in range(0, len(sentences), 2):
        chunk = " ".join(sentences[i:i + 2])
        scenes.append({
            "title": knowledge_point or chunk[:12],
            "narration": chunk,
            "image_prompt": f"educational illustration about: {knowledge_point or chunk[:50]}",
            "duration_hint": max(5, min(15, len(chunk) // 5)),
        })
    return scenes


# ── Avatar overlay ──

def _generate_avatar_overlay(save_path: Path) -> None:
    """Generate a simple circular avatar placeholder."""
    from PIL import Image, ImageDraw

    size = 180
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([0, 0, size - 1, size - 1], fill=(74, 144, 217, 230))
    draw.ellipse([55, 25, 125, 95], fill=(255, 220, 180, 255))
    draw.ellipse([35, 100, 145, 200], fill=(74, 144, 217, 255))
    save_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(save_path, "PNG")


def _overlay_avatar(frame_path: str, avatar_path: Optional[str]) -> None:
    """Paste a small circular avatar badge onto the bottom-right of a frame."""
    if not avatar_path or not Path(avatar_path).exists():
        return
    from PIL import Image, ImageDraw

    try:
        frame = Image.open(frame_path).convert("RGBA")
        size = 110
        avatar = Image.open(avatar_path).convert("RGBA").resize((size, size))
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
        x, y = FRAME_W - 150, FRAME_H - 270
        frame.paste(avatar, (x, y), mask)
        draw = ImageDraw.Draw(frame)
        draw.ellipse([x - 3, y - 3, x + size + 2, y + size + 2], outline=(255, 255, 255, 220), width=3)
        frame.convert("RGB").save(frame_path, "PNG")
    except Exception:
        logger.debug("Avatar overlay failed", exc_info=True)


# ── Main pipeline ──

def generate_fallback_video(
    text: str,
    knowledge_point: str = "",
    avatar_path: Optional[str] = None,
    emit_progress: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Generate teaching video with courseware slides + avatar + narration + audio."""
    def _emit(event: dict):
        if emit_progress:
            try:
                emit_progress(event)
            except Exception:
                pass

    task_id = uuid.uuid4().hex[:12]
    save_dir = OUTPUT_DIR / task_id
    save_dir.mkdir(parents=True, exist_ok=True)
    topic = knowledge_point or text[:30]

    _emit({"stage": "script", "status": "running", "progress": 5, "hint": "正在生成分镜脚本..."})
    scenes = _expand_script(text, knowledge_point)
    total = len(scenes)
    _emit({"stage": "script", "status": "done", "progress": 15, "hint": f"脚本就绪（{total}个场景）"})

    avatar_file = save_dir / "avatar.png"
    if avatar_path and Path(avatar_path).exists():
        avatar_file = Path(avatar_path)
    elif _DEFAULT_AVATAR.exists():
        avatar_file = _DEFAULT_AVATAR
    else:
        _generate_avatar_overlay(_DEFAULT_AVATAR)
        avatar_file = _DEFAULT_AVATAR

    ff = _find_ffmpeg() or "ffmpeg"
    segment_paths: list[str] = []

    for i, scene in enumerate(scenes):
        narration = scene.get("narration", "")
        pct_base = 20 + int(70 * i / total)
        pct_end = 20 + int(70 * (i + 1) / total)
        scene_dir = save_dir / f"scene_{i}"
        scene_dir.mkdir(exist_ok=True)

        _emit({"stage": f"scene_{i}", "status": "running", "progress": pct_base,
               "hint": f"正在生成场景 {i + 1}/{total} 画面..."})
        scene_view = dict(scene)
        scene_view["title"] = scene.get("title") or topic
        raw_image = str(scene_dir / "slide.png")
        try:
            _render_scene_slide(scene_view, i, total, topic, knowledge_point or "知识讲解", "educational", raw_image)
        except Exception:
            logger.warning("Slide render failed for scene %d", i, exc_info=True)
            from app.services.video_pipeline_service import _generate_text_card
            _generate_text_card(narration[:60] or topic, raw_image)

        frame_path = str(scene_dir / "frame.png")
        _compose_frame(narration, raw_image, frame_path)
        _overlay_avatar(frame_path, str(avatar_file) if avatar_file.exists() else None)

        _emit({"stage": f"scene_{i}", "status": "running", "progress": pct_base + 5,
               "hint": f"正在生成场景 {i + 1}/{total} 语音..."})
        audio_path = str(scene_dir / "audio.mp3")
        try:
            duration = _generate_tts(narration, _VOICE, audio_path)
        except Exception:
            logger.warning("TTS failed for scene %d, using silence", i, exc_info=True)
            duration = float(scene.get("duration_hint") or 8)
            silent = str(scene_dir / "audio_silent.mp3")
            import subprocess
            subprocess.run(
                [ff, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                 "-t", str(duration), "-c:a", "aac", silent],
                capture_output=True, timeout=30,
            )
            audio_path = silent
            duration = _probe_duration(audio_path)

        segment_path = str(scene_dir / "segment.mp4")
        try:
            _make_segment(frame_path, audio_path, segment_path, duration)
            segment_paths.append(segment_path)
        except Exception:
            logger.error("Segment creation failed for scene %d", i, exc_info=True)

        _emit({"stage": f"scene_{i}", "status": "done", "progress": pct_end,
               "hint": f"场景 {i + 1}/{total} 完成"})

    if not segment_paths:
        raise RuntimeError("所有场景视频生成失败")

    _emit({"stage": "assemble", "status": "running", "progress": 90, "hint": "正在合成最终视频..."})
    final_video = save_dir / "dh_final.mp4"
    _concat_segments(segment_paths, str(final_video))

    thumbnail = save_dir / "thumbnail.png"
    first_frame = save_dir / "scene_0" / "frame.png"
    cover_path = ""
    if first_frame.exists():
        try:
            from PIL import Image
            with Image.open(first_frame) as img:
                img.convert("RGB").save(thumbnail, "PNG")
            cover_path = str(thumbnail)
        except Exception:
            cover_path = ""

    _emit({"stage": "assemble", "status": "done", "progress": 95, "hint": "视频合成完成"})

    metadata = {
        "task_id": task_id,
        "mode": "fallback",
        "knowledge_point": knowledge_point,
        "num_scenes": len(scenes),
        "scenes": [{"title": s.get("title", ""), "narration": s.get("narration", "")} for s in scenes],
        "video_path": str(final_video),
    }
    (save_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit({"stage": "done", "status": "done", "progress": 100, "hint": "数字人教学视频就绪"})

    return {
        "task_id": task_id,
        "video_path": str(final_video),
        "cover_path": cover_path,
        "audio_path": "",
        "metadata": metadata,
    }

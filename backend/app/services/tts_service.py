"""Text-to-Speech service — local Piper (offline) + OpenAI-compatible API fallback."""
from __future__ import annotations

import hashlib
import io
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Optional

import httpx

from app.core.config import get_settings
from app.core.errors import ErrorCode, ServiceError

logger = logging.getLogger(__name__)

# Cache directory for generated audio
_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "tts_cache"

# Default voices per provider
_DEFAULT_VOICES = {
    "openai": "alloy",
    "deepseek": "alloy",
    "azure": "zh-CN-XiaoxiaoNeural",
}

# ── Local offline neural TTS (Piper) ────────────────────────────────
_TTS_MODELS_DIR = Path(__file__).resolve().parent.parent / "data" / "tts_models"
_piper_voice = None
_piper_lock = threading.Lock()
_piper_synth_lock = threading.Lock()


def _find_ffmpeg() -> Optional[str]:
    p = shutil.which("ffmpeg")
    if p:
        return p
    cand = r"C:\ffmpeg\bin\ffmpeg.exe"
    return cand if os.path.exists(cand) else None


def _get_piper_voice():
    global _piper_voice
    if _piper_voice is not None:
        return _piper_voice if _piper_voice is not False else None
    model_path = _TTS_MODELS_DIR / "zh_CN-huayan-medium.onnx"
    if not model_path.exists():
        _piper_voice = False
        return None
    with _piper_lock:
        if _piper_voice is None:
            try:
                from piper import PiperVoice

                _piper_voice = PiperVoice.load(str(model_path))
            except Exception as exc:
                logger.warning("Piper TTS load failed: %s", exc)
                _piper_voice = False
    return _piper_voice if _piper_voice is not False else None


def _wav_to_mp3(wav_bytes: bytes) -> Optional[bytes]:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        return None
    try:
        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "a.wav")
            mp3_path = os.path.join(td, "a.mp3")
            with open(wav_path, "wb") as f:
                f.write(wav_bytes)
            r = subprocess.run([ffmpeg, "-y", "-i", wav_path, "-q:a", "4", mp3_path], capture_output=True, timeout=60)
            if r.returncode == 0 and os.path.exists(mp3_path):
                with open(mp3_path, "rb") as f:
                    return f.read()
    except Exception:
        pass
    return None


def _synthesize_local(text: str) -> Optional[bytes]:
    """Offline neural TTS via Piper; returns MP3 bytes (or WAV bytes if ffmpeg unavailable)."""
    voice = _get_piper_voice()
    if voice is None:
        return None
    try:
        buf = io.BytesIO()
        with _piper_synth_lock:
            with wave.open(buf, "wb") as wf:
                voice.synthesize_wav(text, wf)
        wav_bytes = buf.getvalue()
    except Exception as exc:
        logger.warning("Piper TTS synth failed: %s", exc)
        return None
    mp3 = _wav_to_mp3(wav_bytes)
    return mp3 if mp3 else wav_bytes


def _get_tts_config() -> dict:
    """Get TTS configuration from settings."""
    settings = get_settings()
    # Reuse LLM settings for TTS (same API base, same key)
    return {
        "api_base": settings.llm_api_base,
        "api_key": settings.llm_api_key,
        "model": "tts-1",
        "voice": getattr(settings, "tts_voice", None) or "alloy",
        "timeout": 60,
    }


def _cache_key(text: str, voice: str, model: str) -> str:
    """Generate cache key for TTS audio."""
    content = f"{text}|{voice}|{model}"
    return hashlib.md5(content.encode()).hexdigest()


def synthesize(
    text: str,
    voice: Optional[str] = None,
    model: Optional[str] = None,
    use_cache: bool = True,
) -> bytes:
    """Convert text to speech using OpenAI-compatible TTS API.

    Returns raw audio bytes (MP3 format).
    Raises ServiceError on failure.
    """
    if not text or not text.strip():
        return b""

    if len(text) > 4096:
        text = text[:4096] + "..."

    cfg = _get_tts_config()
    voice = voice or cfg["voice"]
    model = model or cfg["model"]

    # Check cache
    cache_file = None
    if use_cache:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file = _CACHE_DIR / f"{_cache_key(text, voice, model)}.mp3"
        if cache_file.exists():
            return cache_file.read_bytes()

    # 1) Local offline neural TTS (Piper) — no API key / network required
    local_audio = _synthesize_local(text)
    if local_audio:
        if use_cache and cache_file is not None:
            try:
                cache_file.write_bytes(local_audio)
            except Exception:
                pass
        return local_audio

    # 2) OpenAI-compatible TTS API fallback
    if not cfg["api_key"]:
        raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "TTS API Key 未配置")

    url = f"{cfg['api_base'].rstrip('/')}/audio/speech"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": "mp3",
    }

    try:
        with httpx.Client(timeout=cfg["timeout"]) as client:
            response = client.post(url, json=payload, headers=headers)
            if response.status_code == 401:
                raise ServiceError(ErrorCode.LLM_AUTH_FAILED, "TTS API Key 无效")
            response.raise_for_status()
            audio_bytes = response.content
    except httpx.TimeoutException:
        raise ServiceError(ErrorCode.LLM_TIMEOUT, "TTS 请求超时")
    except httpx.HTTPStatusError as exc:
        raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, f"TTS API 错误: {exc.response.status_code}")
    except Exception as exc:
        raise ServiceError(ErrorCode.LLM_GENERATION_FAILED, f"TTS 生成失败: {exc}")

    # Save to cache
    if use_cache:
        try:
            _CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_bytes(audio_bytes)
        except Exception:
            pass  # Cache write failure is non-critical

    return audio_bytes


def get_audio_path(text: str, voice: Optional[str] = None, model: Optional[str] = None) -> Optional[Path]:
    """Get cached audio file path, or None if not cached."""
    cfg = _get_tts_config()
    voice = voice or cfg["voice"]
    model = model or cfg["model"]
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = _CACHE_DIR / f"{_cache_key(text, voice, model)}.mp3"
    return cache_file if cache_file.exists() else None

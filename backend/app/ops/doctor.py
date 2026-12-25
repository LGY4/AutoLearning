"""Environment self-check for the local AutoLearning deployment.

Usage (from backend/):
    python -m app.ops.doctor

Exit code 0 when no critical issue is found, 1 otherwise.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import socket
import sys
from pathlib import Path
from urllib.parse import urlparse

BACKEND_DIR = Path(__file__).resolve().parents[2]

_results: list[tuple[bool, bool, str, str]] = []


def _check(name: str, ok: bool, detail: str, critical: bool = False) -> None:
    _results.append((ok, critical, name, detail))


def _port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def main() -> int:
    from app.core.config import get_settings

    settings = get_settings()

    # ── LLM configuration ──
    provider = str(getattr(settings, "model_provider", ""))
    if provider == "mock":
        _check("LLM provider", True, "mock（测试/离线模式）")
    elif provider == "openai_compatible":
        key_ok = bool(getattr(settings, "llm_api_key", ""))
        _check(
            "LLM API Key", key_ok,
            f"model={getattr(settings, 'llm_model', '?')} base={getattr(settings, 'llm_api_base', '?')}"
            + ("" if key_ok else "（未配置 LLM_API_KEY，生成/评分会降级）"),
            critical=True,
        )
    else:
        _check("LLM provider", True, f"provider={provider}")

    # ── Repository / database ──
    repo_backend = str(getattr(settings, "repository_backend", "memory"))
    if repo_backend == "postgres":
        db_ok = False
        detail = "无法连接 PostgreSQL"
        try:
            from sqlalchemy import text

            from app.db.session import SessionLocal

            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
            db_ok = True
            detail = "PostgreSQL 连接正常"
        except Exception as exc:
            detail = f"PostgreSQL 连接失败: {str(exc)[:120]}（先运行 WSL 数据库启动脚本）"
        _check("Database (PostgreSQL)", db_ok, detail, critical=True)
    else:
        _check("Database", True, f"repository_backend={repo_backend}（内存模式）")

    # ── Redis ──
    parsed = urlparse(str(getattr(settings, "redis_url", "redis://localhost:6379/0")))
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    redis_ok = _port_open(host, port)
    _check(
        "Redis", redis_ok,
        f"{host}:{port} " + ("连接正常" if redis_ok else "不可用——异步任务会退回本地线程模式"),
    )

    # ── ffmpeg ──
    ff = shutil.which("ffmpeg")
    if not ff and os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe"):
        ff = r"C:\ffmpeg\bin\ffmpeg.exe"
    _check("ffmpeg", bool(ff), ff or "未找到（视频/动画生成不可用，可将 ffmpeg 放到 C:\\ffmpeg\\bin）")

    # ── Local model assets ──
    piper_model = BACKEND_DIR / "app" / "data" / "tts_models" / "zh_CN-huayan-medium.onnx"
    _check("Piper TTS model", piper_model.exists(), str(piper_model) + ("" if piper_model.exists() else "（缺失，本地 TTS 不可用）"))

    chroma_dir = Path(str(getattr(settings, "chroma_persist_dir", "./data/chroma")))
    if not chroma_dir.is_absolute():
        chroma_dir = (BACKEND_DIR / chroma_dir).resolve()
    _check("Chroma data dir", chroma_dir.exists(), str(chroma_dir))

    # ── Optional packages ──
    for mod, label in [
        ("chromadb", "向量库 chromadb"),
        ("sentence_transformers", "本地 embedding/rerank"),
        ("rapidocr_onnxruntime", "图片 OCR"),
        ("fitz", "PyMuPDF PDF 解析"),
        ("docling", "docling PDF/DOCX 高级解析"),
        ("docx", "Word 导出"),
        ("manim", "Manim 动画"),
    ]:
        ok = _has_module(mod)
        _check(label, ok, "已安装" if ok else "未安装（相关能力降级/不可用，非核心阻塞）")

    # ── Running services ──
    for port_, label in [(8000, "后端 API :8000"), (5173, "前端 Vite :5173")]:
        running = _port_open("127.0.0.1", port_)
        _check(label, True, "运行中" if running else "未运行（可用 run-local.ps1 启动）")

    # ── Report ──
    print()
    print("AutoLearning environment check")
    print("-" * 60)
    critical_failures = 0
    for ok, critical, name, detail in _results:
        mark = "OK  " if ok else ("FAIL" if critical else "WARN")
        if not ok and critical:
            critical_failures += 1
        print(f"[{mark}] {name}: {detail}")
    print("-" * 60)
    if critical_failures:
        print(f"{critical_failures} critical issue(s) found.")
        return 1
    print("No critical issue found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

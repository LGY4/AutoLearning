"""System settings overview and readiness matrix (student-facing control plane)."""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.response import ApiResponse, success
from app.schemas.auth import UserDTO
from app.services import embedding_service, resource_service

router = APIRouter()


@router.get("/settings", response_model=ApiResponse[dict])
def system_settings(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    """Sanitized runtime settings overview (no secrets)."""
    _ = current_user
    settings = get_settings()
    try:
        emb_status = embedding_service.get_embedding_status()
    except Exception:
        emb_status = {}
    return success({
        "model": {
            "provider": getattr(settings, "model_provider", ""),
            "model": getattr(settings, "llm_model", ""),
            "api_base": getattr(settings, "llm_api_base", ""),
            "key_configured": bool(getattr(settings, "llm_api_key", "") or getattr(settings, "spark_api_key", "")),
            "cache_ttl_seconds": getattr(settings, "llm_cache_ttl_seconds", 300),
            "cache_max_entries": getattr(settings, "llm_cache_max_entries", 256),
            "fallback_model": getattr(settings, "llm_fallback_model", None),
        },
        "embedding": {
            "provider": getattr(settings, "embedding_provider", ""),
            "model": getattr(settings, "embedding_model", ""),
            "status": emb_status,
        },
        "storage": {
            "repository_backend": getattr(settings, "repository_backend", "memory"),
            "rag_backend": getattr(settings, "rag_backend", "memory"),
            "chroma_dir": getattr(settings, "chroma_persist_dir", ""),
        },
    })


@router.get("/readiness", response_model=ApiResponse[dict])
def system_readiness(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    """Readiness matrix: critical blockers first, then optional capability warnings."""
    _ = current_user
    settings = get_settings()
    checks = []

    def add(name: str, ok: bool, critical: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "critical": bool(critical), "detail": detail})

    provider = str(getattr(settings, "model_provider", ""))
    if provider == "mock":
        add("大模型服务", True, True, "离线 mock 模式（仅测试）")
    elif provider == "openai_compatible":
        key_ok = bool(getattr(settings, "llm_api_key", ""))
        if key_ok:
            add("大模型服务", True, True, f"{getattr(settings, 'llm_model', '')} @ {getattr(settings, 'llm_api_base', '')}")
        else:
            add("大模型服务", False, True, "未配置 API Key，生成与评分将不可用")
    else:
        add("大模型服务", True, True, f"provider={provider}")

    repo_backend = str(getattr(settings, "repository_backend", "memory"))
    if repo_backend == "postgres":
        try:
            from sqlalchemy import text

            from app.db.session import SessionLocal

            with SessionLocal() as db:
                db.execute(text("SELECT 1"))
            add("数据库", True, True, "PostgreSQL 连接正常")
        except Exception as exc:
            add("数据库", False, True, f"PostgreSQL 连接失败：{str(exc)[:80]}")
    else:
        add("数据库", True, True, "内存模式（重启后数据丢失）")

    try:
        emb = embedding_service.get_embedding_status()
        mode = emb.get("active_mode")
        if mode == "deterministic_fallback":
            add("向量嵌入", False, False, "降级为关键词检索（检查本地 embedding 模型）")
        else:
            add("向量嵌入", True, False, f"{emb.get('provider')} / {emb.get('model')}（{mode or '未调用'}）")
    except Exception as exc:
        add("向量嵌入", False, False, str(exc)[:80])

    try:
        redis_ok = resource_service._redis_available()
        add("Redis", redis_ok, False, "异步任务队列可用" if redis_ok else "不可用，异步任务退回本地线程")
    except Exception:
        add("Redis", False, False, "状态未知")

    ff = shutil.which("ffmpeg") or (r"C:\ffmpeg\bin\ffmpeg.exe" if os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe") else None)
    add("ffmpeg", bool(ff), False, str(ff or "未找到（视频/动画生成不可用）"))

    piper = Path(__file__).resolve().parents[2] / "app" / "data" / "tts_models" / "zh_CN-huayan-medium.onnx"
    add("本地语音合成", piper.exists(), False, "Piper 模型就绪" if piper.exists() else "模型缺失（语音合成降级）")

    for mod, label, detail in [
        ("chromadb", "向量库", "向量检索"),
        ("sentence_transformers", "本地嵌入/重排", "语义检索与重排"),
        ("rapidocr_onnxruntime", "图片 OCR", "图片文字识别"),
        ("fitz", "PDF 解析", "PDF 文本提取"),
        ("docling", "高级文档解析", "复杂 PDF/DOCX 解析"),
        ("docx", "Word 导出", "导出 Word 文档"),
    ]:
        ok = importlib.util.find_spec(mod) is not None
        add(label, ok, False, "已安装" if ok else f"未安装（{detail}降级/不可用）")

    critical_failures = sum(1 for c in checks if c["critical"] and not c["ok"])
    warnings = sum(1 for c in checks if not c["critical"] and not c["ok"])
    return success({
        "status": "blocked" if critical_failures else ("degraded" if warnings else "ready"),
        "critical_failures": critical_failures,
        "warnings": warnings,
        "checks": checks,
    })

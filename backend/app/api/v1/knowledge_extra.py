"""Extra knowledge-base sources: web URL import, GitHub repo import, versioned index management."""
from __future__ import annotations

import html as _html
import re as _re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_current_user
from app.api.v1.knowledge import _require_admin
from app.core.response import ApiResponse, success
from app.schemas.auth import UserDTO
from app.services import rag_service

router = APIRouter()


def _html_to_plain_text(raw_html: str) -> str:
    text = _re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html)
    title_match = _re.search(r"(?is)<title[^>]*>(.*?)</title>", text)
    title = _html.unescape(title_match.group(1)).strip() if title_match else ""
    text = _re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = _re.sub(r"(?is)</(p|div|li|h[1-6]|tr)>", "\n", text)
    text = _re.sub(r"(?s)<[^>]+>", " ", text)
    text = _html.unescape(text)
    text = _re.sub(r"[ \t]+", " ", text)
    text = _re.sub(r"\n\s*\n+", "\n\n", text)
    return (title + "\n\n" if title else "") + text.strip()


class KnowledgeUrlRequest(BaseModel):
    url: str
    title: Optional[str] = None
    workspace: Optional[str] = None


@router.post("/url", response_model=ApiResponse[dict])
def ingest_from_url(payload: KnowledgeUrlRequest, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    """Import a web page as a personal knowledge source (text extracted from HTML)."""
    import httpx

    from app.services.document_ingestion import ingest_document

    url = (payload.url or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        raise HTTPException(status_code=400, detail="请输入以 http:// 或 https:// 开头的链接")
    try:
        resp = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "AutoLearning/1.0"})
        resp.raise_for_status()
        raw = resp.text[:600_000]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"网页获取失败：{str(exc)[:120]}")
    text = _html_to_plain_text(raw)
    if len(text.strip()) < 30:
        raise HTTPException(status_code=400, detail="未能从该网页提取到正文内容")
    title = (payload.title or "").strip() or url.split("//", 1)[-1][:60]
    result = ingest_document(
        user_id=current_user.id, title=title, content=text, subject="网页",
        source="url", extra_metadata={"source_url": url, "workspace": (payload.workspace or "").strip()},
    )
    if result.get("error"):
        raise HTTPException(status_code=500, detail=result["error"])
    return success({"title": title, "url": url, **result})


class KnowledgeGithubRequest(BaseModel):
    repo: str
    branch: str = "main"
    path: str = ""
    max_files: int = Field(default=8, ge=1, le=20)
    workspace: Optional[str] = None


@router.post("/github", response_model=ApiResponse[dict])
def ingest_from_github(payload: KnowledgeGithubRequest, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    """Import Markdown/text files from a public GitHub repository directory."""
    import httpx

    from app.services.document_ingestion import ingest_document

    repo = (payload.repo or "").strip().strip("/")
    if not _re.match(r"^[\w.-]+/[\w.-]+$", repo):
        raise HTTPException(status_code=400, detail="仓库格式应为 owner/repo")
    api_base = f"https://api.github.com/repos/{repo}/contents/{payload.path.strip('/')}"
    headers = {"User-Agent": "AutoLearning/1.0", "Accept": "application/vnd.github+json"}
    try:
        listing = httpx.get(api_base, params={"ref": payload.branch}, headers=headers, timeout=20, follow_redirects=True)
        listing.raise_for_status()
        entries = listing.json()
        if isinstance(entries, dict):
            entries = [entries]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"GitHub 访问失败：{str(exc)[:120]}")
    files = [
        e for e in entries
        if e.get("type") == "file" and str(e.get("name", "")).lower().endswith((".md", ".txt", ".rst"))
    ][: payload.max_files]
    if not files:
        raise HTTPException(status_code=400, detail="该目录下没有可导入的 Markdown/文本文件")
    ingested = []
    for f in files:
        try:
            content_resp = httpx.get(f["download_url"], headers={"User-Agent": "AutoLearning/1.0"}, timeout=20, follow_redirects=True)
            content_resp.raise_for_status()
            content = content_resp.text[:400_000]
            if len(content.strip()) < 30:
                continue
            title = f"{repo}:{f['name']}"
            ingest_document(
                user_id=current_user.id, title=title, content=content, subject="GitHub",
                source="github", extra_metadata={"source_url": f.get("html_url", ""), "workspace": (payload.workspace or "").strip()},
            )
            ingested.append(title)
        except Exception:
            continue
    if not ingested:
        raise HTTPException(status_code=400, detail="未能导入任何文件")
    return success({"repo": repo, "ingested": ingested, "count": len(ingested)})


@router.get("/index/versions", response_model=ApiResponse[dict])
def knowledge_index_versions(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    _ = current_user
    return success(rag_service.get_index_meta())


class KnowledgeIndexRollbackRequest(BaseModel):
    version: int


@router.post("/index/rollback", response_model=ApiResponse[dict])
def knowledge_index_rollback(payload: KnowledgeIndexRollbackRequest, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    _require_admin(current_user)
    try:
        return success(rag_service.rollback_knowledge_index(payload.version))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

"""Resource library assistant — an agent-style helper that operates on the user's own resources.

Supported actions (deterministic intent routing, LLM optional with safe fallbacks):
- search: find resources by keyword (full-text + jieba token fallback)
- overview: counts by status/type/source, low-quality resources, duplicate titles
- summarize: summarize selected/matched resources (LLM with extractive fallback)
- suggest_tags: propose tags per resource (LLM with jieba keyword fallback)
- answer: answer a question grounded in the user's resources with citations
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from uuid import UUID

from app.core.config import get_settings
from app.repositories.vertical_loop_repository import repository
from app.schemas.resource import LearningResource

logger = logging.getLogger(__name__)

_EMBED_CACHE: dict = {}

_STOPWORDS = set(
    "帮我 请 找一下 找 搜索 查找 一下 关于 我的 资源 里 中 有哪些 有没有 的 相关 内容 资料 一些 看看 查看 列出 显示 什么 怎么 吗 呢 和 与 及 是 都在".split()
)

_TYPE_LABELS = {
    "document": "文档", "quiz": "题目", "mindmap": "思维导图", "video": "视频",
    "animation": "动画", "code_case": "代码", "reading": "阅读", "flowchart": "流程图", "ppt": "PPT",
}
_SOURCE_LABELS = {"generated": "系统生成", "upload": "导入", "manual": "手动", "bilibili": "B站"}
_STATUS_LABELS = {
    "draft": "草稿", "generating": "生成中", "generated": "已生成", "reviewing": "审核中",
    "published": "已发布", "archived": "已归档", "failed": "失败", "deleted": "已删除",
}


def _is_mock() -> bool:
    try:
        return str(getattr(get_settings(), "model_provider", "")).lower() == "mock"
    except Exception:
        return False


def _all_resources(user_id: UUID) -> List[dict]:
    return repository.list_user_resources(user_id)


def _serialize(r: dict) -> dict:
    return {
        "resource_id": r.get("resource_id"),
        "title": r.get("title"),
        "knowledge_point": r.get("knowledge_point"),
        "resource_type": r.get("resource_type"),
        "status": r.get("status"),
        "source_type": r.get("source_type"),
        "quality_score": r.get("quality_score"),
        "tags": list(r.get("tags") or []),
    }


def _tokens(query: str) -> List[str]:
    q = (query or "").strip()
    if not q:
        return []
    out: List[str] = []
    try:
        import jieba

        for t in jieba.lcut_for_search(q):
            t = t.strip()
            if len(t) >= 2 and t not in _STOPWORDS and t not in out:
                out.append(t)
    except Exception:
        pass
    if not out:
        cleaned = re.sub(r"[，。？！、,.?!\s]+", " ", q).strip()
        out = [w for w in cleaned.split() if w and w not in _STOPWORDS][:5]
    return out[:6]


def _extract_query(message: str) -> str:
    tokens = _tokens(message)
    return " ".join(tokens) if tokens else (message or "").strip()


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5 or 1.0
    nb = sum(y * y for y in b) ** 0.5 or 1.0
    return dot / (na * nb)


def semantic_search(user_id: UUID, query: str, limit: int = 6, items: Optional[List[dict]] = None) -> List[dict]:
    """Vector similarity over the user's resources (local embeddings, cached per resource text)."""
    query = (query or "").strip()
    if not query:
        return []
    items = items if items is not None else _all_resources(user_id)
    if not items:
        return []
    by_id = {str(r.get("resource_id")): r for r in items}
    # 1) Persistent Chroma index (synced lazily from the current resource list)
    try:
        from app.services import resource_index_service

        if resource_index_service.sync_user_resources(user_id, items):
            index_hits = resource_index_service.search(user_id, query, limit=limit)
            if index_hits:
                out = [by_id[rid] for rid, _score in index_hits if rid in by_id]
                if out:
                    return out
    except Exception:
        logger.debug("Persistent resource index unavailable, using in-memory embeddings", exc_info=True)
    # 2) Fallback: on-demand embeddings with in-memory cache
    try:
        from app.services import embedding_service

        q_vec = embedding_service.embed_text(query[:500])
    except Exception:
        return []
    cache = _EMBED_CACHE.setdefault(str(user_id), {})
    scored = []
    for r in items[:60]:
        rid = str(r.get("resource_id"))
        text = " ".join([
            r.get("title") or "", r.get("knowledge_point") or "",
            r.get("content_preview") or "", " ".join(r.get("tags") or []),
        ])[:600]
        key = str(hash(text))
        entry = cache.get(rid)
        if not entry or entry[0] != key:
            try:
                vec = embedding_service.embed_text(text)
            except Exception:
                continue
            entry = (key, vec)
            cache[rid] = entry
        sim = _cosine(q_vec, entry[1])
        if sim > 0.25:
            scored.append((sim, r))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [r for _, r in scored[:limit]]


def search_resources(user_id: UUID, query: str, limit: int = 8, semantic: bool = True) -> List[dict]:
    query = (query or "").strip()
    if not query:
        return []
    items = _all_resources(user_id)
    matched = repository.search_user_resource_ids(user_id, query)
    hits = [r for r in items if str(r.get("resource_id")) in matched]
    if not hits:
        tokens = _tokens(query)
        id_set: set = set()
        for t in tokens:
            id_set |= repository.search_user_resource_ids(user_id, t)
        hits = [r for r in items if str(r.get("resource_id")) in id_set]
        if tokens:
            def _score(r: dict) -> int:
                hay = " ".join([
                    r.get("title") or "", r.get("knowledge_point") or "", " ".join(r.get("tags") or []),
                ]).lower()
                return sum(1 for t in tokens if t.lower() in hay)

            hits.sort(key=_score, reverse=True)
    if semantic and not _is_mock():
        seen = {str(h.get("resource_id")) for h in hits}
        for r in semantic_search(user_id, query, limit=limit, items=items):
            if str(r.get("resource_id")) not in seen:
                hits.append(r)
                seen.add(str(r.get("resource_id")))
    return hits[:limit]


def _owned_resources(user_id: UUID, resource_ids: Optional[List[UUID]]) -> List[LearningResource]:
    out: List[LearningResource] = []
    for rid in resource_ids or []:
        try:
            resource = repository.get_resource(UUID(str(rid)))
        except Exception:
            resource = None
        if resource is not None and resource.user_id == user_id:
            out.append(resource)
    return out


# ── Summarize ────────────────────────────────────────────────────────


def _extractive_summary(content: str, max_len: int = 300) -> str:
    text = re.sub(r"[#*`>\-]+", " ", content or "")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?；;])", text) if s.strip()]
    if not sentences:
        sentences = [text]
    out = ""
    for sentence in sentences:
        if len(out) + len(sentence) > max_len:
            break
        out += sentence
    return out or text[:max_len]


def _summarize_resource(resource: LearningResource) -> str:
    content = resource.content or ""
    fallback = _extractive_summary(content)
    if _is_mock():
        return fallback
    try:
        from app.services.model_gateway import generate_text

        prompt = (
            "请用 3-5 句简洁的中文总结下面这个学习资源的核心内容：\n"
            f"标题：{resource.title}\n知识点：{resource.knowledge_point}\n内容：\n{content[:3000]}"
        )
        text = (generate_text(prompt, fallback=fallback) or "").strip()
        return text if text and "mock" not in text.lower() else fallback
    except Exception:
        return fallback


def summarize_resources(user_id: UUID, resource_ids: Optional[List[UUID]] = None, query: str = "") -> dict:
    resources = _owned_resources(user_id, resource_ids)
    if not resources and query:
        hits = search_resources(user_id, _extract_query(query), limit=3)
        resources = _owned_resources(user_id, [UUID(h["resource_id"]) for h in hits if h.get("resource_id")])
    if not resources:
        return {
            "action": "summarize",
            "reply": "请先勾选要总结的资源，或在问题中包含知识点关键词（例如“总结快速排序”）。",
            "results": [],
            "tools_used": ["summarize"],
        }
    resources = resources[:3]
    parts = []
    results = []
    for res in resources:
        summary = _summarize_resource(res)
        parts.append(f"《{res.title}》\n{summary or '（内容为空）'}")
        results.append({
            "resource_id": str(res.resource_id),
            "title": res.title,
            "knowledge_point": res.knowledge_point,
            "resource_type": res.resource_type.value if hasattr(res.resource_type, "value") else str(res.resource_type),
            "status": res.status.value if hasattr(res.status, "value") else str(res.status),
            "source_type": (res.metadata or {}).get("source_type", "generated"),
            "quality_score": res.quality_score,
        })
    return {
        "action": "summarize",
        "reply": "\n\n".join(parts),
        "results": results,
        "tools_used": ["summarize"],
    }


# ── Tag suggestions ─────────────────────────────────────────────────


def _heuristic_tags(resource: LearningResource) -> List[str]:
    tags: List[str] = []
    title = (resource.title or "").strip()
    kp = (resource.knowledge_point or "").strip()
    if kp and len(kp) <= 20:
        tags.append(kp)
    if title and len(title) <= 16 and title not in tags:
        tags.append(title)
    try:
        import jieba.analyse

        for word in jieba.analyse.extract_tags(f"{title}。{kp}。{resource.content or ''}", topK=4):
            if len(word) >= 2 and word not in tags:
                tags.append(word)
    except Exception:
        pass
    if not tags:
        tags = _tokens(title)[:3]
    existing = set((resource.metadata or {}).get("tags") or [])
    return [t for t in tags if t not in existing][:5]


def _suggest_resource_tags(resource: LearningResource) -> List[str]:
    heuristic = _heuristic_tags(resource)
    if _is_mock():
        return heuristic
    try:
        from app.services.model_gateway import generate_json

        prompt = (
            "请为下面的学习资源推荐 3-5 个简短中文标签（每个不超过 8 个字，不要重复已有标签），"
            '只返回 JSON：{"tags": ["标签1", "标签2"]}。\n'
            f"标题：{resource.title}\n知识点：{resource.knowledge_point}\n"
            f"已有标签：{(resource.metadata or {}).get('tags') or []}\n内容摘录：\n{(resource.content or '')[:800]}"
        )
        result = generate_json(prompt, required_keys=["tags"])
        tags = [str(t).strip() for t in (result.get("tags") or []) if str(t).strip()]
        existing = set((resource.metadata or {}).get("tags") or [])
        tags = [t for t in dict.fromkeys(tags) if t not in existing][:5]
        return tags or heuristic
    except Exception:
        return heuristic


def suggest_tags(user_id: UUID, resource_ids: Optional[List[UUID]] = None, query: str = "") -> dict:
    resources = _owned_resources(user_id, resource_ids)
    if not resources and query:
        hits = search_resources(user_id, _extract_query(query), limit=5)
        resources = _owned_resources(user_id, [UUID(h["resource_id"]) for h in hits if h.get("resource_id")])
    if not resources:
        return {
            "action": "suggest_tags",
            "reply": "请先勾选要分析标签的资源，或在问题中包含知识点关键词。",
            "results": [],
            "suggestions": [],
            "suggested_tags": [],
            "tools_used": ["suggest_tags"],
        }
    resources = resources[:5]
    suggestions = []
    union: List[str] = []
    results = []
    for res in resources:
        tags = _suggest_resource_tags(res)
        suggestions.append({"resource_id": str(res.resource_id), "title": res.title, "tags": tags})
        for t in tags:
            if t not in union:
                union.append(t)
        results.append({
            "resource_id": str(res.resource_id),
            "title": res.title,
            "knowledge_point": res.knowledge_point,
            "resource_type": res.resource_type.value if hasattr(res.resource_type, "value") else str(res.resource_type),
            "status": res.status.value if hasattr(res.status, "value") else str(res.status),
            "source_type": (res.metadata or {}).get("source_type", "generated"),
            "quality_score": res.quality_score,
        })
    reply_lines = ["建议标签："]
    for s in suggestions:
        reply_lines.append(f"- 《{s['title']}》：{'、'.join(s['tags']) if s['tags'] else '暂无建议（内容较少）'}")
    reply_lines.append("可在下方点击标签一键添加到对应资源。")
    return {
        "action": "suggest_tags",
        "reply": "\n".join(reply_lines),
        "results": results,
        "suggestions": suggestions,
        "suggested_tags": union[:10],
        "tools_used": ["suggest_tags"],
    }


# ── Overview (duplicates / low quality / counts) ────────────────────


def get_library_overview(user_id: UUID) -> dict:
    items = _all_resources(user_id)
    by_status: dict = {}
    by_type: dict = {}
    by_source: dict = {}
    for r in items:
        s = r.get("status") or "unknown"
        t = r.get("resource_type") or "unknown"
        src = r.get("source_type") or "generated"
        by_status[s] = by_status.get(s, 0) + 1
        by_type[t] = by_type.get(t, 0) + 1
        by_source[src] = by_source.get(src, 0) + 1

    low_quality = sorted(
        (r for r in items if float(r.get("quality_score") or 0) < 0.5),
        key=lambda r: float(r.get("quality_score") or 0),
    )
    groups: dict[str, List[dict]] = {}
    for r in items:
        key = re.sub(r"\s+", "", (r.get("title") or "").lower())
        if key:
            groups.setdefault(key, []).append(r)
    duplicates = [group for group in groups.values() if len(group) > 1]
    return {
        "total": len(items),
        "by_status": by_status,
        "by_type": by_type,
        "by_source": by_source,
        "low_quality_count": len(low_quality),
        "low_quality": [_serialize(r) for r in low_quality[:5]],
        "duplicate_groups": len(duplicates),
        "duplicates": [[_serialize(r) for r in group] for group in duplicates[:5]],
    }


def _overview_reply(overview: dict) -> str:
    lines = [f"资源库共 {overview['total']} 个资源。"]
    if overview["by_type"]:
        lines.append("按类型：" + " / ".join(f"{_TYPE_LABELS.get(k, k)} {v}" for k, v in overview["by_type"].items()))
    if overview["by_status"]:
        lines.append("按状态：" + " / ".join(f"{_STATUS_LABELS.get(k, k)} {v}" for k, v in overview["by_status"].items()))
    if overview["by_source"]:
        lines.append("按来源：" + " / ".join(f"{_SOURCE_LABELS.get(k, k)} {v}" for k, v in overview["by_source"].items()))
    if overview["duplicate_groups"]:
        lines.append(f"发现 {overview['duplicate_groups']} 组标题重复的资源，建议合并或删除重复项。")
    else:
        lines.append("未发现标题重复的资源。")
    if overview["low_quality_count"]:
        lines.append(f"有 {overview['low_quality_count']} 个资源质量分低于 50%，建议重写或重新生成。")
    return "\n".join(lines)


def overview(user_id: UUID) -> dict:
    ov = get_library_overview(user_id)
    results = ov["low_quality"][:]
    for group in ov["duplicates"]:
        results.extend(group)
    # de-dup results by resource_id
    seen = set()
    unique_results = []
    for r in results:
        rid = r.get("resource_id")
        if rid not in seen:
            seen.add(rid)
            unique_results.append(r)
    return {
        "action": "overview",
        "reply": _overview_reply(ov),
        "results": unique_results[:10],
        "overview": ov,
        "tools_used": ["overview"],
    }


# ── Grounded Q&A ─────────────────────────────────────────────────────


def _answer_from_resources(user_id: UUID, question: str) -> dict:
    hits = search_resources(user_id, _extract_query(question), limit=4)
    if not hits:
        return {
            "action": "answer",
            "reply": f"在你的资源库中没有找到与「{question}」相关的资源。可以换一个关键词，或先生成/导入相关资源。",
            "results": [],
            "tools_used": ["answer"],
        }
    context_parts = []
    results = []
    for h in hits[:3]:
        try:
            full = repository.get_resource(UUID(str(h["resource_id"])))
        except Exception:
            full = None
        content = getattr(full, "content", "") or ""
        context_parts.append(f"【{h.get('title')}】（知识点：{h.get('knowledge_point')}）\n{content[:1200]}")
        results.append(_serialize(h))
    try:
        from app.services import memory_service

        notes = memory_service.get_memory_notes(user_id)
        for kp, note in notes.items():
            if any(kp and kp in str(h.get("knowledge_point") or "") for h in hits):
                context_parts.append(f"【学习记忆】{kp}：{note}")
    except Exception:
        pass

    reply = ""
    if not _is_mock():
        try:
            from app.services.model_gateway import generate_text

            prompt = (
                "你是学生的学习资源库助手。请仅根据下面提供的个人资源内容回答问题，"
                "引用资源时使用《资源标题》格式；如果资料不足请明确说明。\n\n"
                + "\n\n".join(context_parts)
                + f"\n\n问题：{question}"
            )
            text = (generate_text(prompt) or "").strip()
            if text and "mock" not in text.lower():
                reply = text
        except Exception:
            reply = ""

    if not reply:
        snippets = []
        for part in context_parts[:3]:
            first_line = part.split("\n", 1)
            head = first_line[0]
            body = _extractive_summary(first_line[1] if len(first_line) > 1 else "", max_len=120)
            snippets.append(f"{head}：{body}" if body else head)
        reply = "在你的资源库中找到以下相关内容，供参考：\n" + "\n".join(f"- {s}" for s in snippets)
    return {"action": "answer", "reply": reply, "results": results, "tools_used": ["answer"]}


# ── Actionable proposals (assistant suggests, user confirms) ─────────


def _selected_dicts(selected: List[LearningResource]) -> List[dict]:
    return [
        {
            "resource_id": str(r.resource_id),
            "title": r.title,
            "status": r.status.value if hasattr(r.status, "value") else str(r.status),
            "quality_score": r.quality_score,
            "created_at": getattr(r, "created_at", None),
        }
        for r in selected
    ]


def build_proposal(user_id: UUID, message: str, selected: List[LearningResource]) -> Optional[dict]:
    msg = message or ""
    sel = _selected_dicts(selected)

    if any(k in msg for k in ("归档", "archive")):
        days_match = re.search(r"(\d+)\s*天", msg)
        days = int(days_match.group(1)) if days_match else None
        candidates = sel if sel else [
            r for r in _all_resources(user_id) if r.get("status") in ("draft", "generated")
        ]
        if days is not None and not sel:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            filtered = []
            for r in candidates:
                created = r.get("created_at")
                if not created:
                    continue
                try:
                    dt = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if dt <= cutoff:
                        filtered.append(r)
                except Exception:
                    continue
            candidates = filtered
        ids = [str(r.get("resource_id")) for r in candidates]
        if ids:
            desc = f"归档 {len(ids)} 个草稿资源" + (f"（创建超过 {days} 天）" if days is not None else "")
            return {"action": "archive", "resource_ids": ids, "tag": None, "description": desc, "label": "确认归档"}

    if any(k in msg for k in ("加标签", "打标签", "添加标签")) and any(k in msg for k in ("低质量", "质量差", "低于", "差")):
        tag_match = re.search(r"[「\"'“]([^」\"'”]+)[」\"'”]", msg)
        tag = tag_match.group(1).strip() if tag_match else "待复查"
        pct = re.search(r"低于\s*(\d+)\s*%", msg)
        threshold = int(pct.group(1)) / 100 if pct else 0.5
        if sel:
            targets = [r for r in sel if float(r.get("quality_score") or 0) < threshold]
        else:
            targets = [r for r in _all_resources(user_id) if float(r.get("quality_score") or 0) < threshold]
        ids = [str(r.get("resource_id")) for r in targets]
        if ids:
            return {
                "action": "add_tag", "resource_ids": ids, "tag": tag,
                "description": f"给 {len(ids)} 个低质量资源添加标签「{tag}」",
                "label": f"确认添加标签「{tag}」",
            }

    if "发布" in msg and ("草稿" in msg or "选中" in msg):
        targets = sel if sel else [
            r for r in _all_resources(user_id) if r.get("status") in ("draft", "generated", "reviewing")
        ]
        targets = [r for r in targets if r.get("status") in ("draft", "generated", "reviewing")]
        ids = [str(r.get("resource_id")) for r in targets]
        if ids:
            return {"action": "publish", "resource_ids": ids, "tag": None, "description": f"发布 {len(ids)} 个待发布资源", "label": "确认发布"}

    return None


def execute_proposal(user_id: UUID, action: str, resource_ids: List[UUID], tag: Optional[str] = None) -> dict:
    if action not in {"archive", "publish", "add_tag"}:
        raise ValueError("不支持的助手操作")
    if not resource_ids:
        raise ValueError("没有可操作的资源")
    if action == "add_tag":
        tag = (tag or "").strip()
        if not tag or len(tag) > 32:
            raise ValueError("标签不能为空且不超过 32 字符")
    from app.services import audit_service, resource_library

    result = resource_library.batch_action(user_id, list(resource_ids), action, tag=tag)
    audit_service.log(
        user_id, f"assistant.{action}",
        requested=result.get("requested"), affected=result.get("affected"), tag=tag,
    )
    return result


# ── Multi-turn context ───────────────────────────────────────────────


def _history_resource_ids(history: Optional[List[dict]]) -> List[str]:
    """Latest assistant message that carried resource results."""
    if not history:
        return []
    for entry in reversed(history):
        if not isinstance(entry, dict):
            continue
        ids = entry.get("resource_ids") or []
        if entry.get("role") == "assistant" and isinstance(ids, list) and ids:
            return [str(x) for x in ids]
    return []


def _resolve_from_history(msg: str, hist_ids: List[str]) -> List[UUID]:
    """Resolve references like 第一个 / 这个 / 这些 to previously returned resource IDs."""
    if not hist_ids:
        return []
    picked: List[str] = []
    if any(k in msg for k in ("这些", "它们", "全部", "所有")):
        picked = hist_ids[:20]
    else:
        ordinal = None
        for pattern, idx in (
            ("第一个", 0), ("第1个", 0), ("第二个", 1), ("第2个", 1),
            ("第三个", 2), ("第3个", 2), ("第四个", 3), ("第4个", 3),
        ):
            if pattern in msg:
                ordinal = idx
                break
        if ordinal is not None and len(hist_ids) > ordinal:
            picked = [hist_ids[ordinal]]
        elif any(k in msg for k in ("这个", "它", "前面", "上一个")):
            picked = hist_ids[:3]
    out: List[UUID] = []
    for raw in picked:
        try:
            out.append(UUID(raw))
        except (ValueError, TypeError):
            continue
    return out


# ── Intent routing ───────────────────────────────────────────────────


def handle_message(
    user_id: UUID,
    message: str = "",
    resource_ids: Optional[List[UUID]] = None,
    history: Optional[List[dict]] = None,
) -> dict:
    msg = (message or "").strip()
    selected = _owned_resources(user_id, resource_ids)
    if not selected and history:
        resolved = _resolve_from_history(msg, _history_resource_ids(history))
        if resolved:
            selected = _owned_resources(user_id, resolved)
    if not msg and not selected:
        raise ValueError("请输入问题，或先勾选资源")
    if len(msg) > 500:
        raise ValueError("问题过长（最多 500 字）")

    if msg:
        proposal = build_proposal(user_id, msg, selected)
        if proposal:
            return {
                "action": "propose",
                "reply": f"我准备执行以下操作：{proposal['description']}。\n请确认后执行（不会自动修改你的资源）。",
                "results": [],
                "proposal": proposal,
                "tools_used": ["propose"],
            }

    if any(k in msg for k in ("标签", "tag")):
        action = "suggest_tags"
    elif any(k in msg for k in ("总结", "摘要", "概括", "讲了什么", "讲什么")):
        action = "summarize"
    elif any(k in msg for k in ("重复", "低质量", "质量差", "概览", "统计", "总览", "整体情况", "概况", "检查")):
        action = "overview"
    elif any(k in msg for k in ("找", "搜索", "查找", "有哪些", "有没有", "关于", "列出")):
        action = "search"
    elif msg.endswith("?") or msg.endswith("？") or any(k in msg for k in ("什么", "为什么", "如何", "怎么", "解释", "区别")):
        action = "answer"
    elif selected:
        action = "summarize"
    else:
        action = "search"

    if action == "overview":
        return overview(user_id)
    if action == "summarize":
        return summarize_resources(user_id, [r.resource_id for r in selected], msg)
    if action == "suggest_tags":
        return suggest_tags(user_id, [r.resource_id for r in selected], msg)
    if action == "answer":
        return _answer_from_resources(user_id, msg)

    hits = search_resources(user_id, _extract_query(msg), limit=8)
    if not hits:
        reply = f"没有找到与「{_extract_query(msg)}」相关的资源。"
    else:
        lines = [f"在资源库中找到 {len(hits)} 个相关资源："]
        for r in hits:
            quality = round(float(r.get("quality_score") or 0) * 100)
            lines.append(
                f"- 《{r.get('title')}》 · {_TYPE_LABELS.get(r.get('resource_type'), r.get('resource_type'))}"
                f" · {_STATUS_LABELS.get(r.get('status'), r.get('status'))} · 质量 {quality}%"
            )
        reply = "\n".join(lines)
    return {
        "action": "search",
        "reply": reply,
        "results": [_serialize(r) for r in hits],
        "tools_used": ["search"],
    }


# ── In-editor AI actions (summarize / rewrite / continue / tags) ─────


def _summarize_text(text: str) -> str:
    fallback = _extractive_summary(text, max_len=220)
    if _is_mock():
        return fallback
    try:
        from app.services.model_gateway import generate_text

        prompt = f"请用 3-5 句简洁的中文总结下面这段学习内容：\n{text[:3000]}"
        out = (generate_text(prompt, fallback=fallback) or "").strip()
        return out if out and "mock" not in out.lower() else fallback
    except Exception:
        return fallback


def _rewrite_text(target: str) -> str:
    fallback = re.sub(r"\n{3,}", "\n\n", target).strip()
    if _is_mock():
        return fallback
    try:
        from app.services.model_gateway import generate_text

        prompt = (
            "请将下面这段学习笔记润色为更清晰、简洁的 Markdown（保留原意与结构，不要添加无关内容，"
            "只输出润色后的正文）：\n" + target[:4000]
        )
        out = (generate_text(prompt, fallback=fallback) or "").strip()
        return out if out and "mock" not in out.lower() else fallback
    except Exception:
        return fallback


def _continue_text(text: str) -> str:
    fallback = "- 结合上文继续展开相关概念与示例。\n- 可以补充一个常见误区与对比总结。"
    if _is_mock():
        return fallback
    try:
        from app.services.model_gateway import generate_text

        prompt = (
            "请基于下面学习笔记的最后部分续写 1-2 段 Markdown 内容（保持相同风格，"
            "补充例子或小结，只输出续写部分）：\n" + text[-2000:]
        )
        out = (generate_text(prompt, fallback=fallback) or "").strip()
        return out if out and "mock" not in out.lower() else fallback
    except Exception:
        return fallback


def _tags_for_text(resource: LearningResource, text: str, top_k: int = 5) -> List[str]:
    tags: List[str] = []
    title = (resource.title or "").strip()
    kp = (resource.knowledge_point or "").strip()
    if kp and len(kp) <= 20:
        tags.append(kp)
    if title and len(title) <= 16 and title not in tags:
        tags.append(title)
    if not _is_mock():
        try:
            from app.services.model_gateway import generate_json

            prompt = (
                "请为下面的学习内容推荐 3-5 个简短中文标签（每个不超过 8 个字），"
                '只返回 JSON：{"tags": ["标签1", "标签2"]}。\n' + f"标题：{title}\n内容：\n{text[:1200]}"
            )
            result = generate_json(prompt, required_keys=["tags"])
            llm_tags = [str(t).strip() for t in (result.get("tags") or []) if str(t).strip()]
            if llm_tags:
                tags = llm_tags + tags
        except Exception:
            pass
    try:
        import jieba.analyse

        for word in jieba.analyse.extract_tags(f"{title}。{text}", topK=top_k):
            if len(word) >= 2 and word not in tags:
                tags.append(word)
    except Exception:
        pass
    existing = set((resource.metadata or {}).get("tags") or [])
    return [t for t in dict.fromkeys(tags) if t not in existing][:top_k]


def _explain_text(target: str, context: str) -> str:
    fallback = _extractive_summary(target or context, max_len=220) or "这段内容说明了相关概念的要点与用法。"
    if _is_mock():
        return f"通俗解释：{fallback}"
    try:
        from app.services.model_gateway import generate_text

        prompt = (
            "请用通俗易懂的中文解释下面这段学习内容（可结合上下文），3-5 句话，"
            "先给结论再给例子：\n"
            f"上下文：{context[:800]}\n\n需要解释的内容：{target[:1000]}"
        )
        out = (generate_text(prompt, fallback=fallback) or "").strip()
        return out if out and "mock" not in out.lower() else fallback
    except Exception:
        return fallback


def _make_question(target: str, context: str) -> dict:
    source = target or context
    fallback = {
        "question_type": "short_answer",
        "stem": f"请简要说明：{source[:48]}",
        "options": [],
        "answer": _extractive_summary(context or source, max_len=160),
        "explanation": "根据原文要点作答。",
    }
    if _is_mock():
        return fallback
    try:
        from app.services.model_gateway import generate_json

        prompt = (
            "根据下面学习内容出一道练习题，返回严格 JSON："
            '{"question_type":"short_answer","stem":"题干","options":[],"answer":"参考答案","explanation":"解析"}。'
            "若出选择题，question_type 用 choice 并在 options 中列出选项。\n"
            f"内容：{(context or source)[:1500]}\n重点：{target[:300]}"
        )
        q = generate_json(prompt, required_keys=["stem", "answer"])
        stem = str(q.get("stem") or "").strip()
        answer = str(q.get("answer") or "").strip()
        if not stem or not answer:
            return fallback
        qtype = str(q.get("question_type") or "short_answer")
        if qtype not in {"choice", "blank", "short_answer", "programming", "case_analysis"}:
            qtype = "short_answer"
        options = q.get("options") if isinstance(q.get("options"), list) else []
        return {
            "question_type": qtype,
            "stem": stem,
            "options": [str(o) for o in options][:6],
            "answer": answer,
            "explanation": str(q.get("explanation") or "").strip(),
        }
    except Exception:
        return fallback


def _make_flashcard(target: str, context: str, title: str) -> dict:
    front = target.strip() if target.strip() else (title or _extractive_summary(context, 40))
    if len(front) > 120:
        front = front[:120] + "…"
    back = _extractive_summary(context or target, max_len=160) or front
    if not _is_mock():
        try:
            from app.services.model_gateway import generate_json

            prompt = (
                "为下面的学习内容制作一张复习闪卡，返回严格 JSON："
                '{"front":"卡片正面（问题或概念，<=60字）","back":"卡片背面（答案或要点，<=120字）"}。\n'
                f"内容：{(context or target)[:1200]}\n重点：{target[:200]}"
            )
            card = generate_json(prompt, required_keys=["front", "back"])
            if str(card.get("front") or "").strip() and str(card.get("back") or "").strip():
                return {"front": str(card["front"]).strip()[:120], "back": str(card["back"]).strip()[:200]}
        except Exception:
            pass
    return {"front": front, "back": back}


def editor_action(
    user_id: UUID,
    resource_id: UUID,
    action: str,
    content: Optional[str] = None,
    selection: Optional[str] = None,
) -> Optional[dict]:
    """Run an AI helper action on the editor's current content (draft) for a resource."""
    allowed = {"summarize", "rewrite", "continue", "tags", "explain", "make_question", "make_flashcard"}
    if action not in allowed:
        raise ValueError("不支持的编辑动作")
    resource = repository.get_resource(resource_id)
    if resource is None or resource.user_id != user_id:
        return None
    text = (content if content is not None else resource.content or "").strip()
    sel = (selection or "").strip()
    base = {
        "resource_id": str(resource_id),
        "knowledge_point": resource.knowledge_point or resource.title,
        "resource_title": resource.title,
    }
    if action == "tags":
        tags = _tags_for_text(resource, text or resource.content or "")
        return {**base, "action": action, "result": "、".join(tags), "tags": tags}
    if not text:
        return {**base, "action": action, "result": "", "message": "内容为空"}
    if action == "summarize":
        result = _summarize_text(text)
    elif action == "rewrite":
        result = _rewrite_text(sel or text)
    elif action == "continue":
        result = _continue_text(text)
        return {**base, "action": action, "result": result, "append": True}
    elif action == "explain":
        result = _explain_text(sel or text, text)
        return {**base, "action": action, "result": result}
    elif action == "make_question":
        question = _make_question(sel, text)
        return {**base, "action": action, "result": question["stem"], "question": question}
    else:  # make_flashcard
        card = _make_flashcard(sel, text, resource.title)
        return {**base, "action": action, "result": f"{card['front']} → {card['back']}", "flashcard": card}
    return {
        **base,
        "action": action,
        "result": result,
        "replace_selection": bool(sel) if action == "rewrite" else False,
    }

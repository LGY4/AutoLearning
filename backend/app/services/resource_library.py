"""Personal resource library — list, search, save, delete user resources."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List, Optional
from uuid import UUID, uuid4

from app.repositories.vertical_loop_repository import repository


def _schedule_index(user_id: UUID) -> None:
    try:
        from app.services import resource_index_service

        resource_index_service.schedule_sync(user_id)
    except Exception:
        pass

# Allowed resource lifecycle transitions (draft → reviewing → published ↔ archived).
ALLOWED_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"reviewing", "published", "archived"},
    "generating": {"draft", "failed", "published"},
    "generated": {"reviewing", "published", "archived", "failed"},
    "reviewing": {"published", "archived", "draft"},
    "published": {"archived", "reviewing", "draft"},
    "archived": {"published", "reviewing", "draft"},
    "failed": {"generated", "published", "archived"},
}


def can_transition_status(current: str, target: str) -> bool:
    if current == target:
        return True
    return target in ALLOWED_STATUS_TRANSITIONS.get(current or "", set())


def list_user_resources(
    user_id: UUID,
    resource_type: Optional[str] = None,
    subject: Optional[str] = None,
    keyword: Optional[str] = None,
    status: Optional[str] = None,
    difficulty: Optional[str] = None,
    tag: Optional[str] = None,
    source: Optional[str] = None,
    workflow_id: Optional[str] = None,
    folder: Optional[str] = None,
    favorite: Optional[bool] = None,
    workspace: Optional[str] = None,
    sort: str = "created_at_desc",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    all_resources = repository.list_user_resources(user_id)

    # Overview stats over the full (unfiltered) library
    by_type: dict = {}
    by_status: dict = {}
    by_tag: dict = {}
    by_source: dict = {}
    favorites = 0
    for r in all_resources:
        t = r.get("resource_type", "unknown")
        s = r.get("status", "unknown")
        by_type[t] = by_type.get(t, 0) + 1
        by_status[s] = by_status.get(s, 0) + 1
        src = r.get("source_type") or "generated"
        by_source[src] = by_source.get(src, 0) + 1
        if r.get("favorite"):
            favorites += 1
        for t_tag in r.get("tags") or []:
            by_tag[t_tag] = by_tag.get(t_tag, 0) + 1
    stats = {
        "total": len(all_resources), "by_type": by_type, "by_status": by_status,
        "by_tag": by_tag, "by_source": by_source, "favorites": favorites,
    }

    items = all_resources
    if resource_type:
        items = [r for r in items if r.get("resource_type") == resource_type]
    if status:
        items = [r for r in items if r.get("status") == status]
    if difficulty:
        items = [r for r in items if r.get("difficulty") == difficulty]
    if tag:
        items = [r for r in items if tag in (r.get("tags") or [])]
    if source:
        items = [r for r in items if (r.get("source_type") or "generated") == source]
    if workflow_id:
        items = [r for r in items if (r.get("workflow_id") or "") == workflow_id]
    if folder == "__none__":
        items = [r for r in items if not (r.get("folder") or "").strip()]
    elif folder:
        items = [r for r in items if (r.get("folder") or "").strip() == folder.strip()]
    if workspace == "__none__":
        items = [r for r in items if not (r.get("workspace") or "").strip()]
    elif workspace:
        items = [r for r in items if (r.get("workspace") or "").strip() == workspace.strip()]
    if favorite:
        items = [r for r in items if r.get("favorite")]
    if subject:
        subj = subject.lower()
        items = [r for r in items if subj in (r.get("knowledge_point", "") + r.get("title", "")).lower()]
    if keyword:
        matched_ids = repository.search_user_resource_ids(user_id, keyword)
        items = [r for r in items if str(r.get("resource_id")) in matched_ids]

    items = sorted(items, key=lambda r: r.get("created_at") or "", reverse=True)
    if sort == "created_at_asc":
        items = sorted(items, key=lambda r: r.get("created_at") or "")
    elif sort == "quality_desc":
        items = sorted(items, key=lambda r: r.get("quality_score") or 0, reverse=True)
    elif sort == "title_asc":
        items = sorted(items, key=lambda r: (r.get("title") or "").lower())
    elif sort == "recent_desc":
        items = sorted(
            items,
            key=lambda r: ((r.get("usage") or {}).get("last_used_at") or r.get("updated_at") or r.get("created_at") or ""),
            reverse=True,
        )
    elif sort == "pinned_desc":
        items = sorted(items, key=lambda r: 0 if r.get("pinned") else 1)

    total = len(items)
    start = (page - 1) * page_size
    resources = items[start:start + page_size]
    return {"total": total, "page": page, "page_size": page_size, "resources": resources, "stats": stats}


def list_workspaces(user_id: UUID) -> dict:
    items = repository.list_user_resources(user_id)
    counts: dict = {}
    ungrouped = 0
    for r in items:
        name = (r.get("workspace") or "").strip()
        if name:
            counts[name] = counts.get(name, 0) + 1
        else:
            ungrouped += 1
    return {
        "workspaces": [{"name": n, "count": c} for n, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "ungrouped": ungrouped,
        "total": len(items),
    }


def list_folders(user_id: UUID) -> dict:
    items = repository.list_user_resources(user_id)
    counts: dict = {}
    ungrouped = 0
    for r in items:
        name = (r.get("folder") or "").strip()
        if name:
            counts[name] = counts.get(name, 0) + 1
        else:
            ungrouped += 1
    folders = [{"name": name, "count": count} for name, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return {"folders": folders, "ungrouped": ungrouped, "total": len(items)}


def _folder_resources(user_id: UUID, name: str) -> List[dict]:
    target = (name or "").strip()
    return [
        r for r in repository.list_user_resources(user_id)
        if (r.get("folder") or "").strip() == target
    ]


def rename_folder(user_id: UUID, old_name: str, new_name: str) -> dict:
    old = (old_name or "").strip()
    new = (new_name or "").strip()
    if not old or not new:
        raise ValueError("目录名不能为空")
    if len(new) > 60:
        raise ValueError("目录名不能超过 60 字符")
    affected = 0
    for r in _folder_resources(user_id, old):
        if repository.update_resource(user_id, UUID(str(r["resource_id"])), {"folder": new}) is not None:
            affected += 1
    return {"renamed": affected, "from": old, "to": new}


def delete_folder(user_id: UUID, name: str) -> dict:
    target = (name or "").strip()
    if not target:
        raise ValueError("目录名不能为空")
    affected = 0
    for r in _folder_resources(user_id, target):
        if repository.update_resource(user_id, UUID(str(r["resource_id"])), {"folder": ""}) is not None:
            affected += 1
    return {"ungrouped": affected, "folder": target}


def delete_resource(user_id: UUID, resource_id: UUID) -> bool:
    deleted = repository.delete_resource(user_id, resource_id)
    if deleted:
        _schedule_index(user_id)
    return deleted


def record_usage(user_id: UUID, resource_id: UUID, kind: str) -> dict:
    return repository.record_resource_usage(user_id, resource_id, kind)


def get_resource_usage(user_id: UUID, resource_id: UUID) -> Optional[dict]:
    """Usage counters plus related learning effectiveness for a resource."""
    resource = repository.get_resource(resource_id)
    if resource is None or resource.user_id != user_id:
        return None
    usage = dict((resource.metadata or {}).get("usage") or {})
    records = [
        r for r in repository.list_learning_records(user_id)
        if r.get("knowledge_point") == resource.knowledge_point
    ]
    scores = [float(r.get("score")) for r in records if r.get("score") is not None]
    questions = repository.list_questions(knowledge_point=resource.knowledge_point) if resource.knowledge_point else []
    return {
        "resource_id": str(resource_id),
        "knowledge_point": resource.knowledge_point,
        "usage": usage,
        "learning_records": {
            "count": len(records),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        },
        "question_count": len(questions),
    }


def create_share_token(user_id: UUID, resource_id: UUID, expires_days: Optional[int] = None) -> Optional[dict]:
    resource = repository.get_resource(resource_id)
    if resource is None or resource.user_id != user_id:
        return None
    meta = resource.metadata or {}
    token = meta.get("share_token")
    if not token:
        token = uuid4().hex
        patch: dict = {"share_token": token}
    else:
        patch = {}
    expires_at = meta.get("share_expires_at")
    if expires_days is not None:
        expires_at = (datetime.now(timezone.utc) + timedelta(days=int(expires_days))).isoformat()
        patch["share_expires_at"] = expires_at
    if patch:
        repository.update_resource(user_id, resource_id, {"metadata_patch": patch})
    return {"token": token, "expires_at": expires_at}


def revoke_share_token(user_id: UUID, resource_id: UUID) -> bool:
    resource = repository.get_resource(resource_id)
    if resource is None or resource.user_id != user_id:
        return False
    repository.update_resource(user_id, resource_id, {"metadata_patch": {"share_token": None, "share_expires_at": None}})
    return True


def get_shared_resource(token: str) -> Optional[dict]:
    resource = repository.get_resource_by_share_token(token)
    if resource is None:
        return None
    meta = resource.metadata or {}
    expires = meta.get("share_expires_at")
    if expires:
        try:
            expires_dt = datetime.fromisoformat(str(expires))
            if expires_dt.tzinfo is None:
                expires_dt = expires_dt.replace(tzinfo=timezone.utc)
            if expires_dt <= datetime.now(timezone.utc):
                return {"expired": True}
        except Exception:
            pass
    usage = repository.record_resource_usage(resource.user_id, resource.resource_id, "share_view") or {}
    return {
        "resource_id": str(resource.resource_id),
        "title": resource.title,
        "resource_type": resource.resource_type.value if hasattr(resource.resource_type, "value") else str(resource.resource_type),
        "knowledge_point": resource.knowledge_point,
        "difficulty": resource.difficulty,
        "content": resource.content,
        "tags": list(meta.get("tags") or []),
        "created_at": resource.created_at,
        "share_expires_at": expires,
        "share_views": usage.get("share_view", 0),
    }


def list_deleted_resources(user_id: UUID, limit: int = 200) -> dict:
    items = repository.list_deleted_resources(user_id)
    return {"total": len(items), "resources": items[:limit]}


def restore_resource(user_id: UUID, resource_id: UUID):
    restored = repository.restore_resource(user_id, resource_id)
    if restored is not None:
        _schedule_index(user_id)
    return restored


def permanent_delete_resource(user_id: UUID, resource_id: UUID) -> bool:
    deleted = repository.permanent_delete_resource(user_id, resource_id)
    if deleted:
        _schedule_index(user_id)
    return deleted


def update_resource(user_id: UUID, resource_id: UUID, updates: dict):
    return repository.update_resource(user_id, resource_id, updates)


def list_resource_versions(resource_id: UUID) -> List[dict]:
    return repository.get_resource_versions(resource_id)


def regenerate_resource(user_id: UUID, resource_id: UUID):
    """Regenerate an existing resource's content and store it as a new version."""
    existing = repository.get_resource(resource_id)
    if existing is None or existing.user_id != user_id:
        return None
    from app.services import agent_runtime
    from app.services.base_agent_service import get_base_agent
    profile = repository.get_profile(user_id)
    subject = profile.learning_goal.target_course if profile and profile.learning_goal.target_course else "通用学习"
    base_agent = get_base_agent(user_id, None)
    new_resource = agent_runtime.build_learning_resource(
        user_id, subject, existing.knowledge_point, existing.resource_type, existing.difficulty,
        profile, base_agent=base_agent,
    )
    updated = repository.add_resource_version(user_id, resource_id, new_resource)
    if updated is not None:
        _schedule_index(user_id)
    return updated


def batch_action(
    user_id: UUID,
    resource_ids: List[UUID],
    action: str,
    tag: Optional[str] = None,
    folder: Optional[str] = None,
) -> dict:
    """Apply an action (publish/archive/delete/add_tag/move_folder) to many resources at once."""
    target_status = {"publish": "published", "archive": "archived"}.get(action)
    affected = 0
    for rid in resource_ids:
        if action == "delete":
            if delete_resource(user_id, rid):
                affected += 1
        elif action == "add_tag":
            if not tag:
                continue
            resource = repository.get_resource(rid)
            if resource is None or resource.user_id != user_id:
                continue
            existing = list((resource.metadata or {}).get("tags") or [])
            new_tags = existing if tag in existing else existing + [tag]
            if len(new_tags) > 20:
                continue
            if update_resource(user_id, rid, {"tags": new_tags}) is not None:
                affected += 1
        elif action == "move_folder":
            if folder is None:
                continue
            resource = repository.get_resource(rid)
            if resource is None or resource.user_id != user_id:
                continue
            if update_resource(user_id, rid, {"folder": folder.strip()}) is not None:
                affected += 1
        elif target_status:
            current = repository.get_resource(rid)
            if current is None or current.user_id != user_id:
                continue
            cur_status = current.status.value if hasattr(current.status, "value") else str(current.status)
            if not can_transition_status(cur_status, target_status):
                continue
            if update_resource(user_id, rid, {"status": target_status}) is not None:
                affected += 1
    if action == "delete" and affected:
        _schedule_index(user_id)
    return {"action": action, "requested": len(resource_ids), "affected": affected, "tag": tag, "folder": folder}


def build_export_bundle(user_id: UUID, resource_ids: List[UUID]) -> tuple[bytes, int]:
    """Build a zip archive of the given resources (owned by user) as Markdown files."""
    import io
    import zipfile

    from app.services import resource_service

    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, rid in enumerate(resource_ids, start=1):
            resource = resource_service.get_resource(rid)
            if resource is None or resource.user_id != user_id:
                continue
            safe_title = (resource.title or "resource").replace("/", "_").replace("\\", "_")[:60]
            header = (
                f"# {resource.title}\n\n"
                f"- 知识点: {resource.knowledge_point}\n"
                f"- 类型: {resource.resource_type.value}\n"
                f"- 难度: {resource.difficulty}\n\n---\n\n"
            )
            zf.writestr(f"{idx:02d}_{safe_title}.md", header + (resource.content or ""))
            count += 1
    return buf.getvalue(), count


def diff_resource_versions(resource_id: UUID, from_version: int, to_version: int):
    """Unified diff between two versions of a resource (content). Returns None if a version is missing."""
    import difflib

    versions = repository.get_resource_versions(resource_id)
    by_no = {int(v.get("version_no", 0)): v for v in versions}
    if from_version not in by_no or to_version not in by_no:
        return None
    a = (by_no[from_version].get("content") or "").splitlines()
    b = (by_no[to_version].get("content") or "").splitlines()
    diff_lines = list(difflib.unified_diff(a, b, fromfile=f"v{from_version}", tofile=f"v{to_version}", lineterm=""))
    added = sum(1 for line in diff_lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff_lines if line.startswith("-") and not line.startswith("---"))
    text = "\n".join(diff_lines)
    if len(text) > 20000:
        text = text[:20000] + "\n... (truncated)"
    return {
        "from_version": from_version,
        "to_version": to_version,
        "added": added,
        "removed": removed,
        "diff": text,
    }


def get_wrong_questions(user_id: UUID, limit: int = 100) -> List[dict]:
    """Aggregate the user's wrong answers from answer history into a wrong-question book."""
    history = repository.get_user_answer_history(user_id)
    wrong: dict = {}
    for rec in history:
        if rec.get("is_correct"):
            continue
        if rec.get("grading_method") == "fallback":
            continue  # ungraded (LLM unavailable) — don't pollute wrong-question book
        qid = str(rec.get("question_id") or "")
        if not qid:
            continue
        entry = wrong.get(qid)
        submitted = rec.get("submitted_at")
        if entry is None:
            wrong[qid] = {"wrong_count": 1, "last_submitted": submitted}
        else:
            entry["wrong_count"] += 1
            if submitted and (not entry["last_submitted"] or submitted > entry["last_submitted"]):
                entry["last_submitted"] = submitted

    results: List[dict] = []
    ordered = sorted(wrong.items(), key=lambda kv: kv[1].get("last_submitted") or "", reverse=True)
    for qid, meta in ordered[:limit]:
        try:
            q = repository.get_question(UUID(qid))
        except Exception:
            q = None
        if not q:
            continue
        results.append({
            "question_id": qid,
            "knowledge_point": q.get("knowledge_point"),
            "question_type": q.get("question_type"),
            "stem": q.get("stem"),
            "options": q.get("options"),
            "answer": q.get("answer"),
            "explanation": q.get("explanation"),
            "difficulty_level": q.get("difficulty_level"),
            "subject": q.get("subject"),
            "wrong_count": meta["wrong_count"],
            "last_submitted": meta["last_submitted"],
        })
    return results


def update_question(question_id: UUID, updates: dict):
    return repository.update_question(question_id, updates)


def update_content_as_new_version(user_id: UUID, resource_id: UUID, content: str):
    """Manually edit resource content, stored as a new version (keeps history intact)."""
    from app.services import resource_service

    existing = resource_service.get_resource(resource_id)
    if existing is None or existing.user_id != user_id:
        return None
    new_resource = existing.model_copy(update={"content": content})
    updated = repository.add_resource_version(user_id, resource_id, new_resource)
    if updated is not None:
        _schedule_index(user_id)
    return updated


def restore_version(user_id: UUID, resource_id: UUID, version_no: int):
    """Roll content back to a previous version (saved as a brand-new version)."""
    resource = repository.get_resource(resource_id)
    if resource is None or resource.user_id != user_id:
        return None
    versions = repository.get_resource_versions(resource_id)
    target = next((v for v in versions if int(v.get("version_no", 0)) == int(version_no)), None)
    if target is None:
        return None
    return update_content_as_new_version(user_id, resource_id, target.get("content") or "")


RESOURCE_TEMPLATES = [
    {
        "id": "study_note",
        "name": "学习笔记",
        "description": "概念 + 要点 + 示例 + 疑问的结构化笔记（康奈尔式）",
        "resource_type": "document",
        "content": "# 标题\n\n## 核心概念\n- 用自己的话解释这个概念\n\n## 关键要点\n1. \n2. \n3. \n\n## 示例 / 推导\n```\n\n```\n\n## 我的疑问\n- \n\n## 一句话总结\n",
    },
    {
        "id": "mistake_review",
        "name": "错题复盘",
        "description": "记录错题、错因与正确思路，便于二次复习",
        "resource_type": "document",
        "content": "# 错题复盘\n\n## 题目\n> \n\n## 我的错误答案\n- \n\n## 错误原因\n- [ ] 概念不清\n- [ ] 审题失误\n- [ ] 计算/实现错误\n\n## 正确思路\n1. \n2. \n\n## 同类题 / 巩固\n- \n",
    },
    {
        "id": "reading_note",
        "name": "阅读笔记",
        "description": "整理一篇文章/一章书的核心观点与摘录",
        "resource_type": "reading",
        "content": "# 阅读笔记\n\n## 出处\n- 标题 / 链接：\n\n## 核心观点\n- \n\n## 金句摘录\n> \n\n## 对我的启发\n- \n\n## 可行动项\n- [ ] \n",
    },
    {
        "id": "project_log",
        "name": "项目/实验记录",
        "description": "记录目标、步骤、结果与反思",
        "resource_type": "document",
        "content": "# 项目记录\n\n## 目标\n- \n\n## 环境与步骤\n1. \n2. \n\n## 结果\n- \n\n## 问题与解决\n| 问题 | 原因 | 解决 |\n|---|---|---|\n|  |  |  |\n\n## 反思与下一步\n- \n",
    },
]


def list_templates() -> List[dict]:
    return RESOURCE_TEMPLATES


# ── Question Bank ─────────────────────────────────────────────────


def list_questions(
    knowledge_point: Optional[str] = None,
    question_type: Optional[str] = None,
    subject: Optional[str] = None,
    difficulty: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    all_questions = repository.list_questions(knowledge_point, question_type, subject, difficulty)
    total = len(all_questions)
    start = (page - 1) * page_size
    questions = all_questions[start:start + page_size]
    return {"total": total, "page": page, "page_size": page_size, "questions": questions}


def get_question(question_id: UUID) -> Optional[dict]:
    return repository.get_question(question_id)


def save_question(data: dict) -> dict:
    required = ("question_type", "stem")
    for key in required:
        if key not in data or not data[key]:
            raise ValueError(f"Missing required field: {key}")
    return repository.save_question(data)


def delete_question(question_id: UUID) -> bool:
    return repository.delete_question(question_id)


def save_answer_record(data: dict) -> dict:
    return repository.save_answer_record(data)


def get_user_answer_history(user_id: UUID, question_id: Optional[UUID] = None, limit: int = 200) -> List[dict]:
    return repository.get_user_answer_history(user_id, question_id, limit)

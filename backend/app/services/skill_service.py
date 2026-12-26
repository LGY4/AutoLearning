"""User-editable learning skills (templates) layered on the built-in resource templates."""
from __future__ import annotations

import time
from typing import List
from uuid import UUID, uuid4

from app.repositories.vertical_loop_repository import repository
from app.services.resource_library import RESOURCE_TEMPLATES

_ALLOWED_TYPES = {"document", "reading", "mindmap", "quiz", "code_case"}


def list_skills(user_id: UUID) -> List[dict]:
    builtin = [
        {**t, "builtin": True, "id": f"builtin:{t['id']}"}
        for t in RESOURCE_TEMPLATES
    ]
    user_skills: List[dict] = []
    for ev in repository.list_user_records(user_id, "skill", limit=500):
        if ev.get("op") == "delete":
            continue
        sid = ev.get("skill_id")
        if sid and not any(s["id"] == sid for s in user_skills):
            user_skills.append({
                "id": sid,
                "skill_id": sid,
                "name": ev.get("name", ""),
                "description": ev.get("description", ""),
                "content": ev.get("content", ""),
                "resource_type": ev.get("resource_type", "document"),
                "builtin": False,
            })
    return builtin + user_skills


def create_skill(user_id: UUID, name: str, description: str = "", content: str = "", resource_type: str = "document") -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("技能名称不能为空")
    if len(name) > 40:
        raise ValueError("技能名称不能超过 40 字符")
    if resource_type not in _ALLOWED_TYPES:
        resource_type = "document"
    skill = {
        "skill_id": f"user:{uuid4().hex[:10]}",
        "name": name,
        "description": (description or "").strip()[:200],
        "content": content or "",
        "resource_type": resource_type,
        "created_at": time.time(),
    }
    repository.append_user_record(user_id, "skill", {"op": "upsert", **skill, "_ts": time.time()})
    return {**skill, "id": skill["skill_id"], "builtin": False}


def delete_skill(user_id: UUID, skill_id: str) -> bool:
    if not skill_id.startswith("user:"):
        return False  # built-in skills cannot be deleted
    existing = {s["id"] for s in list_skills(user_id)}
    if skill_id not in existing:
        return False
    repository.append_user_record(user_id, "skill", {"op": "delete", "skill_id": skill_id, "_ts": time.time()})
    return True

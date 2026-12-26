"""Inspectable learning memory: L1 events, L2 per-knowledge-point facts, L3 profile summary.

Overrides (notes / hidden knowledge points) are stored as append-only user records.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Dict, List
from uuid import UUID

from app.repositories.vertical_loop_repository import repository

_PROFILE_EVENT_TYPES = (
    "exercise_grade", "adaptive_quiz", "conversation_behavior",
    "wrong_points", "resource_consumption", "path_node_complete", "diagnostic_quiz",
)


def _overrides(user_id: UUID) -> Dict[str, dict]:
    latest: Dict[str, dict] = {}
    for ev in repository.list_user_records(user_id, "memory", limit=1000):
        kp = ev.get("knowledge_point")
        if not kp:
            continue
        merged = {**latest.get(kp, {}), **{k: v for k, v in ev.items() if k != "_ts"}}
        merged["_ts"] = ev.get("_ts", 0)
        latest[kp] = merged
    return latest


def _l1_events(user_id: UUID, limit: int = 40) -> List[dict]:
    items: List[dict] = []
    try:
        for rec in repository.get_user_answer_history(user_id, limit=30):
            items.append({
                "type": "答题",
                "title": ("答对" if rec.get("is_correct") else "答错") + f"（{rec.get('score', 0)} 分）",
                "detail": rec.get("question_id") and "",
                "at": rec.get("submitted_at") or "",
            })
    except Exception:
        pass
    for ev_type in _PROFILE_EVENT_TYPES:
        try:
            for ev in repository.list_events_by_type(user_id, ev_type, limit=10):
                payload = ev.get("event_payload") or {}
                kp = payload.get("knowledge_point") or payload.get("subject") or ""
                created = ev.get("created_at")
                items.append({
                    "type": ev_type,
                    "title": str(kp or "学习行为"),
                    "detail": "、".join(f"{k}={v}" for k, v in payload.items() if k not in ("dimension", "sr_card") and not isinstance(v, (dict, list)))[:80],
                    "at": created.isoformat() if hasattr(created, "isoformat") else str(created or ""),
                })
        except Exception:
            continue
    items.sort(key=lambda x: x.get("at") or "", reverse=True)
    return items[:limit]


def get_memory(user_id: UUID) -> dict:
    profile = repository.get_profile(user_id)
    overrides = _overrides(user_id)

    records = repository.list_learning_records(user_id)
    by_kp: Dict[str, List[dict]] = {}
    for rec in records:
        kp = rec.get("knowledge_point")
        if kp:
            by_kp.setdefault(kp, []).append(rec)

    l2: List[dict] = []
    weak_topics: List[str] = []
    if profile:
        kp_profile = profile.knowledge_profile
        weak_topics = list(kp_profile.weak_topics or [])
        dims = kp_profile.topic_dimensions or {}
        for kp, dim in dims.items():
            recs = by_kp.get(kp, [])
            scores = [float(r.get("score")) for r in recs if r.get("score") is not None]
            override = overrides.get(kp, {})
            if override.get("hidden"):
                continue
            l2.append({
                "knowledge_point": kp,
                "dimensions": {
                    "mastery": dim.mastery, "application": dim.application,
                    "memory": dim.memory, "understanding": dim.understanding,
                },
                "mastery_score": round(dim.composite_score, 2),
                "weak": kp in weak_topics,
                "evidence": {
                    "practice_count": len(recs),
                    "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
                    "last_at": recs[-1].get("created_at") if recs else None,
                },
                "note": override.get("note") or "",
                "pinned": bool(override.get("pinned")),
            })
    l2.sort(key=lambda item: (not item["weak"], -item["mastery_score"], item["knowledge_point"]))

    l3 = {
        "summary": "根据你的答题、资源使用与复习记录形成的个性化学习画像。",
        "learning_style": profile.learning_preference.learning_style if profile else "mixed",
        "target_course": profile.learning_goal.target_course if profile else "",
        "current_goal": profile.learning_goal.current_goal if profile else "",
        "overall_level": profile.knowledge_profile.overall_level if profile else "beginner",
        "weak_topics": [kp for kp in weak_topics if not overrides.get(kp, {}).get("hidden")],
        "known_topics": list(profile.knowledge_profile.known_topics or []) if profile else [],
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    }
    return {
        "l3": l3,
        "l2": l2,
        "l1": _l1_events(user_id),
        "forgotten_count": sum(1 for o in overrides.values() if o.get("hidden")),
    }


def update_memory(user_id: UUID, knowledge_point: str, note: str = None, hidden: bool = None, pinned: bool = None) -> dict:
    kp = (knowledge_point or "").strip()
    if not kp:
        raise ValueError("知识点不能为空")
    if len(kp) > 80:
        raise ValueError("知识点过长")
    record = {"knowledge_point": kp, "_ts": time.time()}
    if note is not None:
        record["note"] = str(note).strip()[:300]
    if hidden is not None:
        record["hidden"] = bool(hidden)
    if pinned is not None:
        record["pinned"] = bool(pinned)
    repository.append_user_record(user_id, "memory", record)
    return {"knowledge_point": kp, "note": record.get("note"), "hidden": record.get("hidden"), "pinned": record.get("pinned")}


def get_memory_notes(user_id: UUID) -> Dict[str, str]:
    return {kp: o["note"] for kp, o in _overrides(user_id).items() if o.get("note") and not o.get("hidden")}

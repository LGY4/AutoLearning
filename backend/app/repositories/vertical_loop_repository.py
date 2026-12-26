from __future__ import annotations

from typing import Dict, List, Optional

import logging
from contextlib import contextmanager
from collections.abc import Generator
from datetime import datetime, timezone
from uuid import UUID, uuid4


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _resource_source(meta: dict, generated_by: Optional[str]) -> tuple[str, Optional[str]]:
    """Derive (source_type, source_origin) for a resource from its metadata/generator."""
    meta = meta or {}
    source_type = meta.get("source_type")
    if not source_type:
        source_type = "upload" if generated_by == "user_upload" else "generated"
    origin = meta.get("filename") or meta.get("source_url") or meta.get("url") or None
    return source_type, origin

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _merge_profiles(conv_profile: "StudentProfile", master: "StudentProfile") -> "StudentProfile":
    """Merge conversation profile changes onto master profile.

    Three-layer merge strategy:
    - Knowledge layer: confidence-weighted merge via merge_dimensions
    - Preference layer: sliding-window weighted blend
    - Basic layer: direct overwrite (latest wins)
    """
    from app.schemas.profile import DynamicUpdate, KnowledgeDimension
    from app.services.strategy_engine import merge_dimensions, compute_known_topics, compute_weak_topics, compute_mastery_level

    # ── Knowledge layer: confidence-weighted merge ──
    master_dims = master.knowledge_profile.topic_dimensions
    conv_dims = conv_profile.knowledge_profile.topic_dimensions
    all_kps = set(master_dims.keys()) | set(conv_dims.keys())
    merged_dims: dict[str, KnowledgeDimension] = {}
    for kp in all_kps:
        m = master_dims.get(kp)
        c = conv_dims.get(kp)
        if m and c:
            # Both have data — use merge_dimensions with medium confidence
            merged_dims[kp] = merge_dimensions(m, c, confidence=0.6)
        elif c:
            merged_dims[kp] = c
        else:
            merged_dims[kp] = m

    # Derive weak/known/mastery from merged dimensions
    merged_weak = compute_weak_topics(merged_dims)
    merged_known = compute_known_topics(merged_dims)
    merged_mastery = compute_mastery_level(merged_dims)

    # overall_level: take conversation's if truthy, else master's
    overall_level = conv_profile.knowledge_profile.overall_level
    if not overall_level or overall_level == "unknown":
        overall_level = master.knowledge_profile.overall_level

    new_kp = master.knowledge_profile.model_copy(update={
        "topic_dimensions": merged_dims,
        "overall_level": overall_level,
        "weak_topics": merged_weak,
        "known_topics": merged_known,
        "mastery_level": merged_mastery,
    })

    # ── Preference layer: sliding-window blend ──
    # For string enums, use majority-vote weighted toward conversation
    def _blend_str(conv_val: str, master_val: str, conv_weight: float = 0.7) -> str:
        if conv_val == master_val:
            return conv_val
        # If conversation has a non-default value, prefer it
        if conv_val and conv_val not in ("mixed", "unknown", "medium"):
            return conv_val
        return master_val

    master_pref = master.learning_preference
    conv_pref = conv_profile.learning_preference
    blended_pref = conv_pref.model_copy(update={
        "learning_style": _blend_str(conv_pref.learning_style, master_pref.learning_style),
    })

    master_cog = master.cognitive_profile
    conv_cog = conv_profile.cognitive_profile
    blended_cog = conv_cog.model_copy(update={
        "cognitive_style": _blend_str(conv_cog.cognitive_style, master_cog.cognitive_style),
        "abstract_understanding": _blend_str(conv_cog.abstract_understanding, master_cog.abstract_understanding),
        "hands_on_ability": _blend_str(conv_cog.hands_on_ability, master_cog.hands_on_ability),
        "reading_patience": _blend_str(conv_cog.reading_patience, master_cog.reading_patience),
    })

    # Behavior: take max for numeric fields
    master_beh = master.learning_behavior
    conv_beh = conv_profile.learning_behavior
    blended_beh = conv_beh.model_copy(update={
        "average_study_minutes": max(master_beh.average_study_minutes, conv_beh.average_study_minutes),
        "completion_rate": max(master_beh.completion_rate, conv_beh.completion_rate),
        "recent_scores": (conv_beh.recent_scores or master_beh.recent_scores)[-10:],
    })

    # ── Basic layer: direct overwrite ──
    new_dynamic = DynamicUpdate(
        last_updated_at=now_iso(),
        update_source="conversation_merge",
        update_reason="对话结束，合并画像",
    )
    return master.model_copy(update={
        "knowledge_profile": new_kp,
        "basic_info": conv_profile.basic_info,
        "learning_goal": conv_profile.learning_goal,
        "learning_preference": blended_pref,
        "learning_behavior": blended_beh,
        "cognitive_profile": blended_cog,
        "dynamic_update": new_dynamic,
        "completeness_score": max(master.completeness_score, conv_profile.completeness_score),
        "confidence_score": max(master.confidence_score, conv_profile.confidence_score),
        "version": master.version + 1,
    })


@contextmanager
def _safe_session() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

from app.core.config import get_settings
from app.core.enums import AgentName, AgentTaskStatus, ResourceType
from app.db.models import (
    AgentEventLog,
    AgentTaskModel,
    AgentWorkflowModel,
    AnswerRecordModel,
    AppUser,
    AssessmentSnapshotModel,
    LearningPathModel,
    LearningPathNodeModel,
    LearningRecordModel,
    LearningResourceModel,
    ProfileEventModel,
    QuestionModel,
    RecommendationRecord,
    ResourceVersion,
    StudentProfileHistory,
    StudentProfileModel,
)
from app.db.session import SessionLocal
from app.repositories.mock_store import store
from app.schemas.auth import UserDTO
from app.schemas.learning_path import LearningPath
from app.schemas.learning_record import LearningRecordCreate
from app.schemas.profile import StudentProfile
from app.schemas.recommendation import Recommendation
from app.schemas.resource import LearningResource
from app.schemas.workflow import AgentWorkflow
from app.services import agent_runtime
from app.services.base_agent_service import get_base_agent
from app.repositories.base import VerticalLoopRepositoryProtocol
from app.services.runtime_support import resource_score
from app.workflows.learning_graph import run_workflow

# Backward-compatible alias
VerticalLoopRepository = VerticalLoopRepositoryProtocol


class InMemoryVerticalLoopRepository:
    def get_user_by_username(self, username: str) -> Optional[UserDTO]:
        return store.get_user_by_username(username)

    def get_default_user(self) -> UserDTO:
        return next(iter(store.users.values()))

    def get_profile(self, user_id: UUID) -> Optional[StudentProfile]:
        return store.profiles.get(user_id)

    def get_profile_by_id(self, profile_id: UUID) -> Optional[StudentProfile]:
        for p in store.profiles.values():
            if p.profile_id == profile_id:
                return p
        return None

    def get_profile_versions(self, user_id: UUID) -> List[StudentProfile]:
        return store.profile_versions.get(user_id, [])

    def save_profile(self, profile: StudentProfile) -> StudentProfile:
        return store.upsert_profile(profile)

    def snapshot_profile(self, user_id: UUID) -> StudentProfile:
        master = store.profiles.get(user_id)
        if master is None:
            from app.schemas.profile import BasicInfo, CognitiveProfile, DynamicUpdate, KnowledgeProfile, LearningBehavior, LearningGoalProfile, LearningPreference
            master = StudentProfile(
                profile_id=uuid4(), user_id=user_id, version=1,
                completeness_score=0.0, confidence_score=0.0,
                basic_info=BasicInfo(), knowledge_profile=KnowledgeProfile(),
                learning_goal=LearningGoalProfile(), learning_preference=LearningPreference(),
                learning_behavior=LearningBehavior(), cognitive_profile=CognitiveProfile(),
                dynamic_update=DynamicUpdate(update_source="snapshot"),
            )
        snapshot = master.model_copy(update={"profile_id": uuid4(), "version": 1})
        store.profiles[snapshot.profile_id] = snapshot
        return snapshot

    def save_profile_in_place(self, profile_id: UUID, profile: StudentProfile) -> StudentProfile:
        for uid, p in store.profiles.items():
            if p.profile_id == profile_id:
                updated = profile.model_copy(update={"profile_id": profile_id})
                store.profiles[uid] = updated
                return updated
        store.profiles[profile.user_id] = profile.model_copy(update={"profile_id": profile_id})
        return profile

    def merge_conversation_profile(self, conversation_profile_id: UUID, user_id: UUID) -> Optional[StudentProfile]:
        conv_profile = self.get_profile_by_id(conversation_profile_id)
        master = store.profiles.get(user_id)
        if not conv_profile:
            return master
        if not master:
            store.profiles[user_id] = conv_profile.model_copy(update={"profile_id": uuid4(), "version": 1})
            return store.profiles[user_id]
        merged = _merge_profiles(conv_profile, master)
        saved = store.upsert_profile(merged)
        return saved

    def create_path(self, user_id: UUID, goal: str, subject: str, base_agent_id: Optional[UUID] = None) -> LearningPath:
        return store.create_demo_path(user_id, goal, subject, base_agent_id)

    def get_path(self, user_id: UUID) -> Optional[LearningPath]:
        return store.paths.get(user_id)

    def get_path_by_id(self, path_id: UUID, user_id: UUID) -> Optional[LearningPath]:
        paths = store.path_history.get(user_id, [])
        for p in paths:
            if p.path_id == path_id:
                return p
        return None

    def list_paths(self, user_id: UUID, page: int = 1, page_size: int = 20) -> tuple:
        paths = store.path_history.get(user_id, [])
        total = len(paths)
        start = (page - 1) * page_size
        return paths[start:start + page_size], total

    def delete_path(self, path_id: UUID, user_id: UUID) -> bool:
        paths = store.path_history.get(user_id, [])
        store.path_history[user_id] = [p for p in paths if p.path_id != path_id]
        if store.paths.get(user_id) and store.paths[user_id].path_id == path_id:
            store.paths.pop(user_id, None)
        return True

    def complete_path_node(self, user_id: UUID, node_id: UUID) -> Optional[LearningPath]:
        return store.complete_path_node(user_id, node_id)

    def start_learning_node(self, user_id: UUID, knowledge_point: str) -> Optional[LearningPath]:
        return store.start_learning_node(user_id, knowledge_point)

    def create_workflow(self, user_id: UUID, input_payload: Optional[dict] = None, emit_progress=None) -> AgentWorkflow:
        return store.create_workflow(user_id, input_payload)

    def get_workflow(self, workflow_id: UUID) -> Optional[AgentWorkflow]:
        return store.workflows.get(workflow_id)

    def list_user_workflows(self, user_id: UUID, limit: int = 50) -> List[dict]:
        items = [w for w in store.workflows.values() if w.user_id == user_id]
        items.sort(key=lambda w: str(w.workflow_id), reverse=True)
        out = []
        for w in items[:limit]:
            inputs = store.workflow_inputs.get(w.workflow_id) or {}
            errors = [t.error_message for t in (w.tasks or []) if getattr(t, "error_message", None)]
            out.append({
                "workflow_id": str(w.workflow_id),
                "status": w.status.value if hasattr(w.status, "value") else w.status,
                "current_agent": (w.current_agent.value if hasattr(w.current_agent, "value") else w.current_agent) if w.current_agent else None,
                "task_count": len(w.tasks or []),
                "created_at": None,
                "subject": inputs.get("subject"),
                "knowledge_point": inputs.get("knowledge_point"),
                "difficulty": inputs.get("difficulty"),
                "resource_types": inputs.get("resource_types"),
                "error": errors[0] if errors else None,
            })
        return out

    def get_workflow_input(self, workflow_id: UUID) -> Optional[dict]:
        if workflow_id not in store.workflows:
            return None
        return dict(store.workflow_inputs.get(workflow_id) or {})

    def create_resource(self, user_id: UUID, knowledge_point: str, resource_type: ResourceType, difficulty: str, base_agent_id: Optional[UUID] = None, conversation_id: Optional[UUID] = None) -> LearningResource:
        return store.create_resource(user_id, knowledge_point, resource_type, difficulty, base_agent_id)

    def get_resource(self, resource_id: UUID) -> Optional[LearningResource]:
        r = store.resources.get(resource_id)
        if r is not None and (r.metadata or {}).get("deleted_at"):
            return None
        return r

    def create_recommendations(self, user_id: UUID) -> List[Recommendation]:
        return store.create_recommendations(user_id)

    def get_recommendations(self, user_id: UUID) -> List[Recommendation]:
        return store.recommendations.get(user_id, [])

    def get_pending_suggestions(self, user_id: UUID) -> List[dict]:
        return []  # In-memory store doesn't persist suggestions

    def consume_suggested_generation(self, user_id: UUID, rec: dict) -> None:
        pass  # No-op for in-memory store

    def save_learning_record(self, record: LearningRecordCreate) -> Optional[UUID]:
        record_id = uuid4()
        store.learning_records.append({
            "record_id": record_id,
            "user_id": record.user_id,
            "path_id": record.path_id,
            "resource_id": record.resource_id,
            "knowledge_point": record.knowledge_point,
            "resource_type": record.resource_type,
            "score": record.score,
            "duration_seconds": record.duration_seconds,
            "wrong_points": record.wrong_points,
            "feedback": record.feedback,
            "created_at": now_iso(),
        })
        return record_id

    def list_learning_records(self, user_id: UUID) -> List[dict]:
        records = [r for r in store.learning_records if r["user_id"] == user_id]
        records.sort(key=lambda r: r.get("created_at", ""), reverse=True)
        return records

    def list_questions(self, knowledge_point: Optional[str] = None, question_type: Optional[str] = None, subject: Optional[str] = None, difficulty: Optional[str] = None) -> List[dict]:
        results = store.questions
        if knowledge_point:
            results = [q for q in results if q.get("knowledge_point") == knowledge_point]
        if question_type:
            results = [q for q in results if q.get("question_type") == question_type]
        if subject:
            results = [q for q in results if q.get("subject") == subject]
        if difficulty:
            results = [q for q in results if q.get("difficulty_level") == difficulty]
        return results

    def get_question(self, question_id: UUID) -> Optional[dict]:
        for q in store.questions:
            if str(q.get("id")) == str(question_id):
                return q
        return None

    def save_question(self, data: dict) -> dict:
        qid = str(uuid4())
        record = {"id": qid, "status": "active", **data}
        store.questions.append(record)
        return {"id": qid, "status": "created"}

    def delete_question(self, question_id: UUID) -> bool:
        for q in store.questions:
            if str(q.get("id")) == str(question_id):
                q["status"] = "deleted"
                return True
        return False

    def update_question(self, question_id: UUID, updates: dict) -> Optional[dict]:
        for q in store.questions:
            if str(q.get("id")) == str(question_id):
                for key, value in updates.items():
                    if key not in ("id", "status"):
                        q[key] = value
                return q
        return None

    def save_answer_record(self, data: dict) -> dict:
        record_id = uuid4()
        record = {
            "id": str(record_id),
            "user_id": str(data["user_id"]),
            "question_id": str(data["question_id"]),
            "user_answer": data["user_answer"],
            "is_correct": data.get("is_correct"),
            "score": data.get("score"),
            "grading_method": data.get("grading_method", "exact"),
            "grading_detail": data.get("grading_detail"),
            "time_spent_seconds": data.get("time_spent_seconds"),
            "submitted_at": now_iso(),
        }
        store.answer_records.append(record)
        return {"id": str(record_id), "is_correct": record["is_correct"], "score": record["score"]}

    def get_user_answer_history(self, user_id: UUID, question_id: Optional[UUID] = None, limit: int = 200) -> List[dict]:
        results = [r for r in store.answer_records if r.get("user_id") == str(user_id)]
        if question_id:
            results = [r for r in results if r.get("question_id") == str(question_id)]
        return results[:limit]

    def list_user_resources(self, user_id: UUID) -> List[dict]:
        out = []
        for r in store.resources.values():
            if r.user_id != user_id:
                continue
            meta = r.metadata if isinstance(getattr(r, "metadata", None), dict) else {}
            if meta.get("deleted_at"):
                continue
            generated_by = getattr(r, "generated_by", None)
            source_type, source_origin = _resource_source(meta, generated_by)
            out.append({
                "resource_id": str(r.resource_id),
                "title": r.title,
                "resource_type": r.resource_type.value if hasattr(r.resource_type, 'value') else r.resource_type,
                "knowledge_point": r.knowledge_point,
                "difficulty": r.difficulty,
                "quality_score": r.quality_score,
                "status": r.status.value if hasattr(r.status, 'value') else r.status,
                "created_at": r.created_at.isoformat() if hasattr(r, 'created_at') and r.created_at else None,
                "updated_at": r.created_at.isoformat() if hasattr(r, 'created_at') and r.created_at else None,
                "current_version": 1,
                "content_preview": (r.content or "")[:120],
                "tags": list(meta.get("tags", [])),
                "generated_by": generated_by,
                "source_type": source_type,
                "source_origin": source_origin,
                "workflow_id": meta.get("workflow_id"),
                "usage": meta.get("usage") or {},
                "folder": meta.get("folder") or "",
                "favorite": bool(meta.get("favorite")),
                "pinned": bool(meta.get("pinned")),
                "workspace": meta.get("workspace") or "",
            })
        return out

    def list_deleted_resources(self, user_id: UUID) -> List[dict]:
        out = []
        for r in store.resources.values():
            if r.user_id != user_id:
                continue
            meta = r.metadata if isinstance(getattr(r, "metadata", None), dict) else {}
            deleted_at = meta.get("deleted_at")
            if not deleted_at:
                continue
            generated_by = getattr(r, "generated_by", None)
            source_type, source_origin = _resource_source(meta, generated_by)
            out.append({
                "resource_id": str(r.resource_id),
                "title": r.title,
                "resource_type": r.resource_type.value if hasattr(r.resource_type, 'value') else r.resource_type,
                "knowledge_point": r.knowledge_point,
                "difficulty": r.difficulty,
                "quality_score": r.quality_score,
                "status": "deleted",
                "created_at": r.created_at.isoformat() if hasattr(r, 'created_at') and r.created_at else None,
                "deleted_at": deleted_at,
                "current_version": 1,
                "content_preview": (r.content or "")[:120],
                "tags": list(meta.get("tags", [])),
                "generated_by": generated_by,
                "source_type": source_type,
                "source_origin": source_origin,
            })
        out.sort(key=lambda item: item.get("deleted_at") or "", reverse=True)
        return out

    def search_user_resource_ids(self, user_id: UUID, keyword: str) -> set:
        kw = keyword.lower()
        ids = set()
        for r in store.resources.values():
            if r.user_id != user_id:
                continue
            meta = r.metadata if isinstance(getattr(r, "metadata", None), dict) else {}
            if meta.get("deleted_at"):
                continue
            tags = list(meta.get("tags", []))
            hay = " ".join([r.title or "", r.knowledge_point or "", r.content or "", " ".join(str(t) for t in tags)]).lower()
            if kw in hay:
                ids.add(str(r.resource_id))
        return ids

    def delete_resource(self, user_id: UUID, resource_id: UUID) -> bool:
        r = store.resources.get(resource_id)
        if not r or r.user_id != user_id:
            return False
        meta = dict(r.metadata or {})
        if meta.get("deleted_at"):
            return False
        meta["deleted_at"] = now_iso()
        store.resources[resource_id] = r.model_copy(update={"metadata": meta})
        return True

    def restore_resource(self, user_id: UUID, resource_id: UUID) -> Optional[LearningResource]:
        r = store.resources.get(resource_id)
        if not r or r.user_id != user_id:
            return None
        meta = dict(r.metadata or {})
        if not meta.get("deleted_at"):
            return None
        meta.pop("deleted_at", None)
        restored = r.model_copy(update={"metadata": meta})
        store.resources[resource_id] = restored
        return restored

    def permanent_delete_resource(self, user_id: UUID, resource_id: UUID) -> bool:
        r = store.resources.get(resource_id)
        if not r or r.user_id != user_id:
            return False
        meta = r.metadata if isinstance(r.metadata, dict) else {}
        if not meta.get("deleted_at"):
            return False
        del store.resources[resource_id]
        store.resource_versions.pop(resource_id, None)
        return True

    def save_resource(self, resource: LearningResource) -> LearningResource:
        store.resources[resource.resource_id] = resource
        return resource

    def record_resource_usage(self, user_id: UUID, resource_id: UUID, kind: str) -> dict:
        r = store.resources.get(resource_id)
        if not r or r.user_id != user_id or (r.metadata or {}).get("deleted_at"):
            return {}
        meta = dict(r.metadata or {})
        usage = dict(meta.get("usage") or {})
        usage[kind] = int(usage.get(kind, 0)) + 1
        usage["last_used_at"] = now_iso()
        meta["usage"] = usage
        store.resources[resource_id] = r.model_copy(update={"metadata": meta})
        return usage

    def get_resource_by_share_token(self, token: str) -> Optional[LearningResource]:
        if not token:
            return None
        for r in store.resources.values():
            meta = r.metadata if isinstance(r.metadata, dict) else {}
            if meta.get("share_token") == token and not meta.get("deleted_at"):
                return r
        return None

    def append_audit_log(self, user_id: UUID, action: str, detail: Optional[dict] = None) -> None:
        store.audit_logs.append({
            "user_id": str(user_id), "action": action, "detail": detail or {}, "created_at": now_iso(),
        })

    def list_audit_logs(self, user_id: UUID, limit: int = 50) -> List[dict]:
        logs = [entry for entry in store.audit_logs if entry.get("user_id") == str(user_id)]
        logs.reverse()
        return [{"id": None, "action": e.get("action"), "detail": e.get("detail") or {}, "created_at": e.get("created_at")} for e in logs[:limit]]

    def append_user_record(self, user_id: UUID, kind: str, payload: dict) -> None:
        store.user_records.setdefault(user_id, {}).setdefault(kind, []).append(dict(payload))

    def list_user_records(self, user_id: UUID, kind: str, limit: int = 500) -> List[dict]:
        items = store.user_records.get(user_id, {}).get(kind, [])
        return [dict(x) for x in items[-limit:]]

    def update_resource(self, user_id: UUID, resource_id: UUID, updates: dict) -> Optional[LearningResource]:
        r = store.resources.get(resource_id)
        if not r or r.user_id != user_id or (r.metadata or {}).get("deleted_at"):
            return None
        data = r.model_dump()
        for key in ("title", "status", "difficulty", "knowledge_point"):
            if updates.get(key) is not None:
                data[key] = updates[key]
        if updates.get("quality_score") is not None:
            data["quality_score"] = float(updates["quality_score"])
        if updates.get("tags") is not None:
            meta = dict(data.get("metadata") or {})
            meta["tags"] = updates["tags"]
            data["metadata"] = meta
        if isinstance(updates.get("metadata_patch"), dict):
            meta = dict(data.get("metadata") or {})
            meta.update(updates["metadata_patch"])
            data["metadata"] = meta
        for key in ("folder", "favorite", "pinned", "workspace"):
            if key in updates and updates.get(key) is not None:
                meta = dict(data.get("metadata") or {})
                meta[key] = updates[key]
                data["metadata"] = meta
        updated = LearningResource.model_validate(data)
        store.resources[resource_id] = updated
        return updated

    def get_resource_versions(self, resource_id: UUID) -> List[dict]:
        r = store.resources.get(resource_id)
        if not r:
            return []
        stored = store.resource_versions.get(resource_id)
        if stored:
            return sorted(stored, key=lambda v: v.get("version_no", 0), reverse=True)
        content = r.content or ""
        return [{
            "version_no": 1,
            "status": "active",
            "model_name": getattr(r, "generated_by", None),
            "char_count": len(content),
            "preview": content[:200],
            "content": content,
            "created_at": r.created_at.isoformat() if getattr(r, "created_at", None) else None,
        }]

    def add_resource_version(self, user_id: UUID, resource_id: UUID, new_resource: LearningResource) -> Optional[LearningResource]:
        r = store.resources.get(resource_id)
        if not r or r.user_id != user_id or (r.metadata or {}).get("deleted_at"):
            return None
        versions = store.resource_versions.get(resource_id)
        if not versions:
            old_content = r.content or ""
            versions = [{
                "version_no": 1, "status": "active", "model_name": getattr(r, "generated_by", None),
                "char_count": len(old_content), "preview": old_content[:200], "content": old_content, "created_at": None,
            }]
            store.resource_versions[resource_id] = versions
        data = new_resource.model_dump()
        data["resource_id"] = resource_id
        data["user_id"] = user_id
        data["title"] = r.title
        data["status"] = r.status
        updated = LearningResource.model_validate(data)
        store.resources[resource_id] = updated
        next_no = max(v.get("version_no", 0) for v in versions) + 1
        content = updated.content or ""
        versions.append({
            "version_no": next_no, "status": "active", "model_name": updated.generated_by,
            "char_count": len(content), "preview": content[:200], "content": content, "created_at": None,
        })
        return updated

    def emit_event(self, user_id: UUID, event_type: str, event_payload: dict, confidence: float, source_type: str = "agent", source_id: Optional[UUID] = None) -> UUID:
        event_id = uuid4()
        from app.services.runtime_support import now_iso
        store.profile_events.append({
            "id": event_id,
            "user_id": user_id,
            "event_type": event_type,
            "event_payload": event_payload,
            "confidence": confidence,
            "source_type": source_type,
            "source_id": source_id,
            "status": "pending",
            "error_message": None,
            "created_at": now_iso(),
        })
        return event_id

    def list_pending_events(self, user_id: UUID, limit: int = 20) -> List[dict]:
        return [e for e in store.profile_events if e["user_id"] == user_id and e["status"] == "pending"][:limit]

    def list_events_by_type(self, user_id: UUID, event_type: str, limit: int = 50) -> List[dict]:
        events = [e for e in store.profile_events if e["user_id"] == user_id and e["event_type"] == event_type]
        events.sort(key=lambda e: e.get("created_at", ""), reverse=True)
        return events[:limit]

    def save_review_card(self, user_id: UUID, knowledge_point: str, card_data: dict) -> None:
        store.review_cards.setdefault(user_id, {})[knowledge_point] = dict(card_data)

    def list_review_cards(self, user_id: UUID) -> Dict[str, dict]:
        return {kp: dict(data) for kp, data in store.review_cards.get(user_id, {}).items()}

    def update_event_status(self, event_id: UUID, status: str, error_message: Optional[str] = None) -> None:
        for e in store.profile_events:
            if e["id"] == event_id:
                e["status"] = status
                e["error_message"] = error_message
                break

    def get_latest_profile_version(self, user_id: UUID) -> Optional[int]:
        profile = store.profiles.get(user_id)
        return profile.version if profile else None

    def save_profile_and_update_event(
        self, profile: StudentProfile, event_id: UUID, event_status: str = "applied", error_message: Optional[str] = None
    ) -> StudentProfile:
        result = self.save_profile(profile)
        self.update_event_status(event_id, event_status, error_message)
        return result

    def save_assessment_snapshot(self, user_id: UUID, data: dict) -> dict:
        record = {
            "id": str(uuid4()),
            "user_id": str(user_id),
            "mastery_score": data["mastery_score"],
            "confidence": data["confidence"],
            "stage": data.get("stage", "unknown"),
            "weak_point_count": data.get("weak_point_count", 0),
            "weak_topics": data.get("weak_topics", []),
            "created_at": now_iso(),
        }
        store.assessment_snapshots.insert(0, record)
        # Keep max 50 per user
        uid = str(user_id)
        count = 0
        trimmed = []
        for r in store.assessment_snapshots:
            if r["user_id"] == uid:
                count += 1
                if count > 50:
                    continue
            trimmed.append(r)
        store.assessment_snapshots = trimmed
        return record

    def list_assessment_history(self, user_id: UUID, limit: int = 20) -> List[dict]:
        return [r for r in store.assessment_snapshots if r["user_id"] == str(user_id)][:limit]


class PostgresVerticalLoopRepository:
    def get_user_by_username(self, username: str) -> Optional[UserDTO]:
        with SessionLocal() as db:
            row = db.scalar(select(AppUser).where(AppUser.username == username).limit(1))
            return UserDTO(id=row.id, username=row.username, role=row.role) if row else None

    def get_default_user(self) -> UserDTO:
        with SessionLocal() as db:
            row = db.scalar(select(AppUser).limit(1))
            if not row:
                raise RuntimeError("No users found")
            return UserDTO(id=row.id, username=row.username, role=row.role)

    def get_profile(self, user_id: UUID) -> Optional[StudentProfile]:
        with SessionLocal() as db:
            row = db.scalar(
                select(StudentProfileModel)
                .where(StudentProfileModel.user_id == user_id)
                .order_by(desc(StudentProfileModel.profile_version), desc(StudentProfileModel.updated_at))
                .limit(1)
            )
            if not row:
                return None
            return StudentProfile.model_validate(row.profile_json).model_copy(update={"profile_id": row.id})

    def get_profile_by_id(self, profile_id: UUID) -> Optional[StudentProfile]:
        with SessionLocal() as db:
            row = db.scalar(
                select(StudentProfileModel).where(StudentProfileModel.id == profile_id).limit(1)
            )
            if not row:
                return None
            return StudentProfile.model_validate(row.profile_json).model_copy(update={"profile_id": row.id})

    def get_profile_versions(self, user_id: UUID) -> List[StudentProfile]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(StudentProfileModel)
                .where(StudentProfileModel.user_id == user_id)
                .order_by(StudentProfileModel.profile_version)
                .limit(100)
            ).all()
            return [StudentProfile.model_validate(r.profile_json).model_copy(update={"profile_id": r.id}) for r in rows]

    def get_latest_profile_version(self, user_id: UUID) -> Optional[int]:
        with SessionLocal() as db:
            row = db.scalar(
                select(StudentProfileModel.profile_version)
                .where(StudentProfileModel.user_id == user_id)
                .order_by(desc(StudentProfileModel.profile_version))
                .limit(1)
            )
            return row

    def save_profile(self, profile: StudentProfile) -> StudentProfile:
        with _safe_session() as db:
            latest = db.scalar(
                select(StudentProfileModel)
                .where(StudentProfileModel.user_id == profile.user_id)
                .order_by(desc(StudentProfileModel.profile_version))
                .with_for_update()
                .limit(1)
            )

            next_version = (latest.profile_version + 1) if latest else 1
            new_id = uuid4()
            # Keep the stored JSON's profile_id in sync with the row id, otherwise
            # later reads return a stale id that breaks FK references.
            stored = profile.model_copy(update={"profile_id": new_id, "version": next_version})
            row = StudentProfileModel(
                id=new_id,
                user_id=profile.user_id,
                profile_json=stored.model_dump(mode="json"),
                profile_version=next_version,
                completeness_score=profile.completeness_score,
                confidence_score=profile.confidence_score,
                updated_by=profile.dynamic_update.update_source,
            )
            db.add(row)
            if latest:
                db.add(
                    StudentProfileHistory(
                        profile_id=latest.id,
                        feature_name="student_profile",
                        old_value=latest.profile_json,
                        new_value=stored.model_dump(mode="json"),
                        change_reason=profile.dynamic_update.update_reason,
                        source_type="agent",
                        confidence_score=profile.confidence_score,
                    )
                )
        # Return profile with the actual version and ID from database
        return stored

    def snapshot_profile(self, user_id: UUID) -> StudentProfile:
        master = self.get_profile(user_id)
        if master is None:
            from app.schemas.profile import BasicInfo, CognitiveProfile, DynamicUpdate, KnowledgeProfile, LearningBehavior, LearningGoalProfile, LearningPreference
            master = StudentProfile(
                profile_id=uuid4(), user_id=user_id, version=1,
                completeness_score=0.0, confidence_score=0.0,
                basic_info=BasicInfo(), knowledge_profile=KnowledgeProfile(),
                learning_goal=LearningGoalProfile(), learning_preference=LearningPreference(),
                learning_behavior=LearningBehavior(), cognitive_profile=CognitiveProfile(),
                dynamic_update=DynamicUpdate(update_source="snapshot"),
            )
        snapshot_id = uuid4()
        snapshot = master.model_copy(update={"profile_id": snapshot_id, "version": 1})
        with _safe_session() as db:
            db.add(StudentProfileModel(
                id=snapshot_id, user_id=user_id,
                profile_json=snapshot.model_dump(mode="json"),
                profile_version=1,
                completeness_score=snapshot.completeness_score,
                confidence_score=snapshot.confidence_score,
                updated_by="snapshot",
            ))
        return snapshot

    def save_profile_in_place(self, profile_id: UUID, profile: StudentProfile) -> StudentProfile:
        with _safe_session() as db:
            row = db.get(StudentProfileModel, profile_id)
            if row:
                row.profile_json = profile.model_dump(mode="json")
                row.completeness_score = profile.completeness_score
                row.confidence_score = profile.confidence_score
                row.updated_by = profile.dynamic_update.update_source
        return profile.model_copy(update={"profile_id": profile_id})

    def merge_conversation_profile(self, conversation_profile_id: UUID, user_id: UUID) -> Optional[StudentProfile]:
        conv_profile = self.get_profile_by_id(conversation_profile_id)
        master = self.get_profile(user_id)
        if not conv_profile:
            return master
        if not master:
            # No master profile — conversation profile becomes the master
            return self.save_profile(conv_profile.model_copy(update={"version": 1}))
        merged = _merge_profiles(conv_profile, master)
        return self.save_profile(merged)

    def create_path(self, user_id: UUID, goal: str, subject: str, base_agent_id: Optional[UUID] = None) -> LearningPath:
        profile = self.get_profile(user_id)
        base_agent = get_base_agent(user_id, base_agent_id)
        path = agent_runtime.build_learning_path(user_id, goal, subject, profile, base_agent=base_agent)
        with _safe_session() as db:
            db.add(
                LearningPathModel(
                    id=path.path_id,
                    user_id=path.user_id,
                    title=path.title,
                    strategy={"path_payload": path.model_dump(mode="json"), **path.strategy},
                    status=path.status,
                )
            )
            db.flush()
            for node in path.nodes:
                db.add(
                    LearningPathNodeModel(
                        id=node.node_id,
                        path_id=path.path_id,
                        node_order=node.order,
                        expected_duration_minutes=node.estimated_minutes,
                        node_status=node.status.value,
                        unlock_condition={
                            "knowledge_point": node.knowledge_point,
                            "recommended_resource_types": [item.value for item in node.recommended_resource_types],
                            "reason": node.reason,
                        },
                    )
                )
        return path

    def get_path(self, user_id: UUID) -> Optional[LearningPath]:
        with SessionLocal() as db:
            row = db.scalar(
                select(LearningPathModel)
                .where(LearningPathModel.user_id == user_id, LearningPathModel.deleted_at.is_(None))
                .order_by(desc(LearningPathModel.updated_at))
                .limit(1)
            )
            if not row or not row.strategy or "path_payload" not in row.strategy:
                return None
            return LearningPath.model_validate(row.strategy["path_payload"])

    def get_path_by_id(self, path_id: UUID, user_id: UUID) -> Optional[LearningPath]:
        with SessionLocal() as db:
            row = db.scalar(
                select(LearningPathModel)
                .where(LearningPathModel.id == path_id, LearningPathModel.user_id == user_id)
            )
            if not row or not row.strategy or "path_payload" not in row.strategy:
                return None
            return LearningPath.model_validate(row.strategy["path_payload"])

    def list_paths(self, user_id: UUID, page: int = 1, page_size: int = 20) -> tuple:
        with SessionLocal() as db:
            q = db.query(LearningPathModel).filter(LearningPathModel.user_id == user_id)
            total = q.count()
            rows = (
                q.order_by(desc(LearningPathModel.created_at))
                .offset((page - 1) * page_size)
                .limit(page_size)
                .all()
            )
            paths = []
            for row in rows:
                if row.strategy and "path_payload" in row.strategy:
                    paths.append(LearningPath.model_validate(row.strategy["path_payload"]))
            return paths, total

    def delete_path(self, path_id: UUID, user_id: UUID) -> bool:
        from datetime import datetime, timezone
        with _safe_session() as db:
            row = db.scalar(
                select(LearningPathModel)
                .where(LearningPathModel.id == path_id, LearningPathModel.user_id == user_id, LearningPathModel.deleted_at.is_(None))
            )
            if not row:
                return False
            row.deleted_at = datetime.now(timezone.utc)
            row.status = "deleted"
            return True

    def complete_path_node(self, user_id: UUID, node_id: UUID) -> Optional[LearningPath]:
        from app.core.enums import PathNodeStatus
        with _safe_session() as db:
            # Lock the row to prevent concurrent modifications
            row = db.scalar(
                select(LearningPathModel)
                .where(LearningPathModel.user_id == user_id)
                .order_by(desc(LearningPathModel.updated_at))
                .limit(1)
                .with_for_update()
            )
            if not row or not row.strategy or "path_payload" not in row.strategy:
                return None

            path = LearningPath.model_validate(row.strategy["path_payload"])
            # Find the target node and validate status
            target_node = None
            for node in path.nodes:
                if node.node_id == node_id:
                    target_node = node
                    break
            if target_node is None:
                return None  # node_id not found in path
            if target_node.status == PathNodeStatus.LOCKED:
                return None  # cannot complete a locked node
            if target_node.status == PathNodeStatus.COMPLETED:
                return path  # already completed, no-op

            updated_nodes = []
            found = False
            for node in path.nodes:
                if node.node_id == node_id:
                    updated_nodes.append(node.model_copy(update={"status": PathNodeStatus.COMPLETED}))
                    found = True
                elif found and node.status == PathNodeStatus.LOCKED:
                    updated_nodes.append(node.model_copy(update={"status": PathNodeStatus.AVAILABLE}))
                    found = False
                else:
                    updated_nodes.append(node)

            new_path = path.model_copy(update={"nodes": updated_nodes})
            row.strategy = {"path_payload": new_path.model_dump(mode="json"), **new_path.strategy}

            # Sync learning_path_node table rows
            node_rows = db.scalars(
                select(LearningPathNodeModel).where(LearningPathNodeModel.path_id == row.id)
            ).all()
            node_status_map = {n.knowledge_point: n.status.value if hasattr(n.status, "value") else str(n.status) for n in updated_nodes}
            for nr in node_rows:
                kp_name = nr.unlock_condition.get("knowledge_point", "") if nr.unlock_condition else ""
                if kp_name in node_status_map:
                    nr.node_status = node_status_map[kp_name]

        return new_path

    def start_learning_node(self, user_id: UUID, knowledge_point: str) -> Optional[LearningPath]:
        """Set a node to LEARNING status if it is currently AVAILABLE."""
        from app.core.enums import PathNodeStatus
        with _safe_session() as db:
            row = db.scalar(
                select(LearningPathModel)
                .where(LearningPathModel.user_id == user_id)
                .order_by(desc(LearningPathModel.updated_at))
                .limit(1)
                .with_for_update()
            )
            if not row or not row.strategy or "path_payload" not in row.strategy:
                return None

            path = LearningPath.model_validate(row.strategy["path_payload"])
            updated_nodes = []
            changed = False
            for node in path.nodes:
                if node.knowledge_point == knowledge_point and node.status == PathNodeStatus.AVAILABLE:
                    updated_nodes.append(node.model_copy(update={"status": PathNodeStatus.LEARNING}))
                    changed = True
                else:
                    updated_nodes.append(node)

            if not changed:
                return path

            new_path = path.model_copy(update={"nodes": updated_nodes})
            row.strategy = {"path_payload": new_path.model_dump(mode="json"), **new_path.strategy}

            # Sync learning_path_node table rows
            node_rows = db.scalars(
                select(LearningPathNodeModel).where(LearningPathNodeModel.path_id == row.id)
            ).all()
            node_status_map = {n.knowledge_point: n.status.value if hasattr(n.status, "value") else str(n.status) for n in updated_nodes}
            for nr in node_rows:
                kp_name = nr.unlock_condition.get("knowledge_point", "") if nr.unlock_condition else ""
                if kp_name in node_status_map:
                    nr.node_status = node_status_map[kp_name]

        return new_path

    def create_workflow(self, user_id: UUID, input_payload: Optional[dict] = None, emit_progress=None) -> AgentWorkflow:
        workflow_id = uuid4()
        tasks, events = run_workflow(workflow_id, user_id, input_payload, emit_progress=emit_progress)
        workflow = AgentWorkflow(
            workflow_id=workflow_id,
            user_id=user_id,
            status=AgentTaskStatus.SUCCESS,
            current_agent=AgentName.RECOMMENDATION,
            tasks=tasks,
            events=events,
            logs=[event.model_dump(mode="json") for event in events],
        )
        with _safe_session() as db:
            db.add(
                AgentWorkflowModel(
                    id=workflow.workflow_id,
                    user_id=workflow.user_id,
                    status=workflow.status.value,
                    current_agent=workflow.current_agent.value if workflow.current_agent else None,
                    input_payload=input_payload or {},
                    output_payload={"workflow_payload": workflow.model_dump(mode="json")},
                )
            )
            db.flush()
            for task in tasks:
                db.add(
                    AgentTaskModel(
                        id=task.task_id,
                        workflow_id=task.workflow_id,
                        task_type=task.task_type,
                        agent_name=task.agent_name.value,
                        user_id=user_id,
                        input_payload=task.input_payload,
                        output_payload=task.output_payload,
                        status=task.status.value,
                        progress=task.progress,
                        error_message=task.error_message,
                        retry_count=task.retry_count,
                    )
                )
            db.flush()
            for event in events:
                db.add(
                    AgentEventLog(
                        id=event.event_id,
                        workflow_id=event.workflow_id,
                        task_id=event.task_id,
                        from_agent=event.from_agent.value if event.from_agent else None,
                        to_agent=event.to_agent.value if event.to_agent else None,
                        action=event.action,
                        input_snapshot=event.input_snapshot,
                        output_snapshot=event.output_snapshot,
                        status=event.status.value,
                        progress=event.progress,
                        duration_ms=event.duration_ms,
                    )
                )
        return workflow

    def get_workflow(self, workflow_id: UUID) -> Optional[AgentWorkflow]:
        with SessionLocal() as db:
            row = db.get(AgentWorkflowModel, workflow_id)
            payload = row.output_payload if row else None
            if not payload or "workflow_payload" not in payload:
                return None
            return AgentWorkflow.model_validate(payload["workflow_payload"])

    def list_user_workflows(self, user_id: UUID, limit: int = 50) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(AgentWorkflowModel)
                .where(AgentWorkflowModel.user_id == user_id)
                .order_by(desc(AgentWorkflowModel.created_at))
                .limit(limit)
            ).all()
            out = []
            for row in rows:
                payload = row.output_payload or {}
                wp = payload.get("workflow_payload") or {}
                inp = row.input_payload or {}
                errors = [
                    t.get("error_message")
                    for t in (wp.get("tasks") or [])
                    if isinstance(t, dict) and t.get("error_message")
                ]
                out.append({
                    "workflow_id": str(row.id),
                    "status": row.status,
                    "current_agent": row.current_agent,
                    "task_count": len(wp.get("tasks") or []),
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "subject": inp.get("subject"),
                    "knowledge_point": inp.get("knowledge_point"),
                    "difficulty": inp.get("difficulty"),
                    "resource_types": inp.get("resource_types"),
                    "error": errors[0] if errors else payload.get("error"),
                })
            return out

    def get_workflow_input(self, workflow_id: UUID) -> Optional[dict]:
        with SessionLocal() as db:
            row = db.get(AgentWorkflowModel, workflow_id)
            if row is None:
                return None
            return dict(row.input_payload or {})

    def create_resource(self, user_id: UUID, knowledge_point: str, resource_type: ResourceType, difficulty: str, base_agent_id: Optional[UUID] = None, conversation_id: Optional[UUID] = None) -> LearningResource:
        profile = self.get_profile(user_id)
        subject = profile.learning_goal.target_course if profile and profile.learning_goal.target_course else "通用学习"
        base_agent = get_base_agent(user_id, base_agent_id)
        resource = agent_runtime.build_learning_resource(user_id, subject, knowledge_point, resource_type, difficulty, profile, base_agent=base_agent, conversation_id=conversation_id)
        with _safe_session() as db:
            db.add(
                LearningResourceModel(
                    id=resource.resource_id,
                    user_id=resource.user_id,
                    conversation_id=conversation_id,
                    title=resource.title,
                    resource_type=resource.resource_type.value,
                    content_summary=resource.content[:300],
                    difficulty_level=resource.difficulty,
                    target_profile={"resource_payload": resource.model_dump(mode="json")},
                    status=resource.status.value,
                    quality_score=resource.quality_score,
                )
            )
            db.flush()
            db.add(
                ResourceVersion(
                    resource_id=resource.resource_id,
                    version_no=1,
                    content=resource.content,
                    model_name=get_settings().model_provider,
                    generation_params=resource.metadata,
                    status="active",
                )
            )
        return resource

    def get_resource(self, resource_id: UUID) -> Optional[LearningResource]:
        with SessionLocal() as db:
            row = db.get(LearningResourceModel, resource_id)
            if row is None or row.deleted_at is not None:
                return None
            payload = row.target_profile
            if not payload or "resource_payload" not in payload:
                return None
            return LearningResource.model_validate(payload["resource_payload"])

    def create_recommendations(self, user_id: UUID) -> List[Recommendation]:
        from app.services.strategy_engine import get_resource_params

        with _safe_session() as db:
            profile_row = db.scalar(
                select(StudentProfileModel)
                .where(StudentProfileModel.user_id == user_id)
                .order_by(desc(StudentProfileModel.profile_version), desc(StudentProfileModel.updated_at))
                .limit(1)
            )
            profile = StudentProfile.model_validate(profile_row.profile_json) if profile_row else None

            # Load existing resources
            rows = db.scalars(select(LearningResourceModel).where(LearningResourceModel.user_id == user_id)).all()
            resources: List[LearningResource] = []
            for row in rows:
                payload = row.target_profile or {}
                if "resource_payload" in payload:
                    resources.append(LearningResource.model_validate(payload["resource_payload"]))

            # Get completed resource IDs from learning records
            from app.db.models import LearningRecordModel
            record_rows = db.scalars(
                select(LearningRecordModel.resource_id)
                .where(LearningRecordModel.user_id == user_id)
                .where(LearningRecordModel.resource_id.isnot(None))
            ).all()
            completed_ids = set(record_rows)

            # Score existing resources
            recommendations: List[Recommendation] = []
            existing_types_by_kp: dict[str, set[str]] = {}  # kp -> set of resource types
            for resource in resources:
                score, evidence = resource_score(resource, profile, completed_ids)
                kp = resource.knowledge_point
                existing_types_by_kp.setdefault(kp, set()).add(resource.resource_type.value)
                recommendations.append(
                    Recommendation(
                        recommendation_id=uuid4(),
                        user_id=user_id,
                        resource_id=resource.resource_id,
                        title=resource.title,
                        score=min(1.0, score / 100.0),
                        recommend_reason={
                            "main_reason": "根据画像、薄弱点和资源质量综合排序",
                            "weak_point": kp,
                            "matched_profile": profile.learning_preference.learning_style if profile else "unknown",
                            "evidence": evidence,
                            "recommendation_type": "existing_resource",
                        },
                    )
                )

            # Bridge strategy_engine: generate "should generate" recommendations
            # for weak topics that are missing resource types
            if profile:
                weak_topics = profile.knowledge_profile.weak_topics or []
                style = profile.learning_preference.learning_style
                for kp in weak_topics[:5]:  # limit to top 5 weak topics
                    dim = profile.knowledge_profile.topic_dimensions.get(kp)
                    if not dim:
                        continue
                    params = get_resource_params(dim, style)
                    recommended_types = params.get("resource_types", [])
                    existing_for_kp = existing_types_by_kp.get(kp, set())
                    missing_types = [t for t in recommended_types if t not in existing_for_kp]
                    for rtype in missing_types[:2]:  # max 2 missing types per KP
                        virtual_score = 0.5 + (0.15 if kp in weak_topics else 0)  # base + weak boost
                        recommendations.append(
                            Recommendation(
                                recommendation_id=uuid4(),
                                user_id=user_id,
                                resource_id=None,  # virtual — not yet generated (nullable, no FK target)
                                title=f"生成{rtype}：{kp}",
                                score=virtual_score,
                                recommend_reason={
                                    "main_reason": "根据画像推荐生成该类型资源",
                                    "weak_point": kp,
                                    "matched_profile": style,
                                    "resource_type": rtype,
                                    "dimension_summary": dim.model_dump(),
                                    "recommendation_type": "suggested_generation",
                                },
                            )
                        )

            recommendations.sort(key=lambda item: item.score, reverse=True)
            for item in recommendations:
                db.add(
                    RecommendationRecord(
                        id=item.recommendation_id,
                        user_id=item.user_id,
                        resource_id=item.resource_id,
                        recommend_reason={**item.recommend_reason, "title": item.title},
                        profile_snapshot=profile.model_dump(mode="json") if profile else None,
                        score=item.score,
                    )
                )
        return recommendations

    def get_recommendations(self, user_id: UUID) -> List[Recommendation]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(RecommendationRecord)
                .where(RecommendationRecord.user_id == user_id)
                .order_by(desc(RecommendationRecord.created_at))
                .limit(100)
            ).all()
            return [
                Recommendation(
                    recommendation_id=row.id,
                    user_id=row.user_id,
                    resource_id=row.resource_id,
                    title=(row.recommend_reason or {}).get("title", "推荐资源"),
                    score=float(row.score or 0),
                    recommend_reason=row.recommend_reason or {},
                )
                for row in rows
            ]

    def get_pending_suggestions(self, user_id: UUID) -> List[dict]:
        """Get pending suggested_generation recommendations."""
        with SessionLocal() as db:
            rows = db.scalars(
                select(RecommendationRecord)
                .where(
                    RecommendationRecord.user_id == user_id,
                    RecommendationRecord.completed == False,  # noqa: E712
                )
                .order_by(desc(RecommendationRecord.score))
                .limit(10)
            ).all()
            return [
                {
                    "recommendation_id": row.id,
                    "knowledge_point": (row.recommend_reason or {}).get("knowledge_point", ""),
                    "resource_type": (row.recommend_reason or {}).get("resource_type", "document"),
                    "title": (row.recommend_reason or {}).get("title", ""),
                    "recommendation_type": (row.recommend_reason or {}).get("recommendation_type", ""),
                }
                for row in rows
                if (row.recommend_reason or {}).get("recommendation_type") == "suggested_generation"
            ]

    def consume_suggested_generation(self, user_id: UUID, rec: dict) -> None:
        """Consume a suggested_generation: create the resource and mark recommendation completed."""
        from app.core.enums import ResourceType

        kp = rec.get("knowledge_point", "")
        rtype = rec.get("resource_type", "document")
        if not kp:
            return

        try:
            resource_type = ResourceType(rtype)
        except ValueError:
            resource_type = ResourceType.DOCUMENT

        # Create the resource
        self.create_resource(
            user_id=user_id,
            knowledge_point=kp,
            resource_type=resource_type,
        )

        # Mark recommendation as completed
        rec_id = rec.get("recommendation_id")
        if rec_id:
            with _safe_session() as db:
                row = db.get(RecommendationRecord, rec_id)
                if row:
                    row.completed = True

    def save_learning_record(self, record: LearningRecordCreate) -> Optional[UUID]:
        with _safe_session() as db:
            db_record = LearningRecordModel(
                user_id=record.user_id,
                path_id=record.path_id,
                resource_id=record.resource_id,
                knowledge_point=record.knowledge_point,
                resource_type=record.resource_type,
                score=record.score,
                duration_seconds=record.duration_seconds,
                wrong_points=record.wrong_points,
                feedback=record.feedback,
            )
            db.add(db_record)
            db.flush()
            return db_record.id

    def list_learning_records(self, user_id: UUID, limit: int = 500) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(LearningRecordModel)
                .where(LearningRecordModel.user_id == user_id)
                .order_by(desc(LearningRecordModel.created_at))
                .limit(limit)
            ).all()
            return [
                {
                    "record_id": str(row.id),
                    "user_id": str(row.user_id),
                    "score": row.score,
                    "duration_seconds": row.duration_seconds,
                    "wrong_points": row.wrong_points or [],
                    "knowledge_point": row.knowledge_point,
                    "resource_type": row.resource_type,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ]

    def list_questions(self, knowledge_point: Optional[str] = None, question_type: Optional[str] = None, subject: Optional[str] = None, difficulty: Optional[str] = None, limit: int = 100) -> List[dict]:
        from app.db.models import QuestionModel
        with SessionLocal() as db:
            q = select(QuestionModel).where(QuestionModel.status == "active")
            if knowledge_point:
                q = q.where(QuestionModel.knowledge_point == knowledge_point)
            if question_type:
                q = q.where(QuestionModel.question_type == question_type)
            if subject:
                q = q.where(QuestionModel.subject == subject)
            if difficulty:
                q = q.where(QuestionModel.difficulty_level == difficulty)
            rows = db.scalars(q.order_by(desc(QuestionModel.created_at)).limit(limit)).all()
            return [
                {
                    "id": str(row.id),
                    "knowledge_point": row.knowledge_point,
                    "question_type": row.question_type,
                    "stem": row.stem,
                    "options": row.options,
                    "answer": row.answer,
                    "explanation": row.explanation,
                    "difficulty_level": row.difficulty_level,
                    "subject": row.subject,
                    "tags": row.tags or [],
                }
                for row in rows
            ]

    def get_question(self, question_id: UUID) -> Optional[dict]:
        with SessionLocal() as db:
            row = db.get(QuestionModel, question_id)
            if not row:
                return None
            return {
                "id": str(row.id),
                "knowledge_point": row.knowledge_point,
                "question_type": row.question_type,
                "stem": row.stem,
                "options": row.options,
                "answer": row.answer,
                "explanation": row.explanation,
                "difficulty_level": row.difficulty_level,
                "subject": row.subject,
                "tags": row.tags or [],
            }

    def save_question(self, data: dict) -> dict:
        with _safe_session() as db:
            q = QuestionModel(
                knowledge_point=data.get("knowledge_point", ""),
                question_type=data["question_type"],
                stem=data["stem"],
                options=data.get("options"),
                answer=data.get("answer"),
                explanation=data.get("explanation"),
                difficulty_level=data.get("difficulty_level", "medium"),
                subject=data.get("subject", ""),
                tags=data.get("tags", []),
            )
            db.add(q)
            db.flush()
            db.refresh(q)
            return {"id": str(q.id), "status": "created"}

    def delete_question(self, question_id: UUID) -> bool:
        from datetime import datetime, timezone
        with _safe_session() as db:
            row = db.get(QuestionModel, question_id)
            if not row:
                return False
            row.status = "deleted"
            row.deleted_at = datetime.now(timezone.utc)
            return True

    def update_question(self, question_id: UUID, updates: dict) -> Optional[dict]:
        with _safe_session() as db:
            row = db.get(QuestionModel, question_id)
            if not row or row.status == "deleted":
                return None
            for key, value in updates.items():
                if key == "id":
                    continue
                if hasattr(row, key):
                    setattr(row, key, value)
            db.flush()
            return {
                "id": str(row.id),
                "knowledge_point": row.knowledge_point,
                "question_type": row.question_type,
                "stem": row.stem,
                "options": row.options,
                "answer": row.answer,
                "explanation": row.explanation,
                "difficulty_level": row.difficulty_level,
                "subject": row.subject,
                "tags": row.tags or [],
            }

    def save_answer_record(self, data: dict) -> dict:
        with _safe_session() as db:
            record = AnswerRecordModel(
                user_id=data["user_id"],
                question_id=data["question_id"],
                user_answer=data["user_answer"],
                is_correct=data.get("is_correct"),
                score=data.get("score"),
                grading_method=data.get("grading_method", "exact"),
                grading_detail=data.get("grading_detail"),
                time_spent_seconds=data.get("time_spent_seconds"),
            )
            db.add(record)
            db.flush()
            db.refresh(record)
            return {"id": str(record.id), "is_correct": record.is_correct, "score": float(record.score) if record.score else None}

    def get_user_answer_history(self, user_id: UUID, question_id: Optional[UUID] = None, limit: int = 200) -> List[dict]:
        with SessionLocal() as db:
            q = select(AnswerRecordModel).where(AnswerRecordModel.user_id == user_id)
            if question_id:
                q = q.where(AnswerRecordModel.question_id == question_id)
            q = q.order_by(desc(AnswerRecordModel.submitted_at)).limit(limit)
            rows = db.scalars(q).all()
            return [
                {
                    "id": str(r.id),
                    "question_id": str(r.question_id),
                    "user_answer": r.user_answer,
                    "is_correct": r.is_correct,
                    "score": float(r.score) if r.score else None,
                    "grading_method": r.grading_method,
                    "time_spent_seconds": r.time_spent_seconds,
                    "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None,
                }
                for r in rows
            ]

    def list_user_resources(self, user_id: UUID) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(LearningResourceModel).where(LearningResourceModel.user_id == user_id, LearningResourceModel.deleted_at.is_(None)).order_by(desc(LearningResourceModel.created_at)).limit(500)
            ).all()
            results = []
            for row in rows:
                payload = row.target_profile or {}
                rp = payload.get("resource_payload", {})
                content = rp.get("content", "") or ""
                meta = rp.get("metadata") or {}
                generated_by = rp.get("generated_by")
                source_type, source_origin = _resource_source(meta, generated_by)
                results.append({
                    "resource_id": str(row.id),
                    "title": row.title,
                    "resource_type": row.resource_type,
                    "knowledge_point": rp.get("knowledge_point", ""),
                    "difficulty": row.difficulty_level,
                    "quality_score": float(row.quality_score) if row.quality_score else 0,
                    "status": row.status,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "updated_at": row.updated_at.isoformat() if getattr(row, "updated_at", None) else None,
                    "current_version": row.current_version or 1,
                    "content_preview": content[:120],
                    "tags": list(meta.get("tags", []) or []),
                    "generated_by": generated_by,
                    "source_type": source_type,
                    "source_origin": source_origin,
                    "workflow_id": meta.get("workflow_id"),
                    "usage": meta.get("usage") or {},
                    "folder": meta.get("folder") or "",
                    "favorite": bool(meta.get("favorite")),
                    "pinned": bool(meta.get("pinned")),
                    "workspace": meta.get("workspace") or "",
                })
            return results

    def delete_resource(self, user_id: UUID, resource_id: UUID) -> bool:
        from datetime import datetime, timezone
        with _safe_session() as db:
            row = db.get(LearningResourceModel, resource_id)
            if not row or row.user_id != user_id or row.deleted_at is not None:
                return False
            row.deleted_at = datetime.now(timezone.utc)
            row.status = "deleted"
            return True

    def list_deleted_resources(self, user_id: UUID) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(LearningResourceModel)
                .where(LearningResourceModel.user_id == user_id, LearningResourceModel.deleted_at.isnot(None))
                .order_by(desc(LearningResourceModel.deleted_at))
                .limit(200)
            ).all()
            results = []
            for row in rows:
                payload = row.target_profile or {}
                rp = payload.get("resource_payload", {})
                content = rp.get("content", "") or ""
                meta = rp.get("metadata") or {}
                generated_by = rp.get("generated_by")
                source_type, source_origin = _resource_source(meta, generated_by)
                results.append({
                    "resource_id": str(row.id),
                    "title": row.title,
                    "resource_type": row.resource_type,
                    "knowledge_point": rp.get("knowledge_point", ""),
                    "difficulty": row.difficulty_level,
                    "quality_score": float(row.quality_score) if row.quality_score else 0,
                    "status": "deleted",
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None,
                    "current_version": row.current_version or 1,
                    "content_preview": content[:120],
                    "tags": list(meta.get("tags", []) or []),
                    "generated_by": generated_by,
                    "source_type": source_type,
                    "source_origin": source_origin,
                })
            return results

    def restore_resource(self, user_id: UUID, resource_id: UUID) -> Optional[LearningResource]:
        from sqlalchemy.orm.attributes import flag_modified
        with _safe_session() as db:
            row = db.get(LearningResourceModel, resource_id)
            if not row or row.user_id != user_id or row.deleted_at is None:
                return None
            row.deleted_at = None
            payload = dict(row.target_profile or {})
            rp = dict(payload.get("resource_payload") or {})
            restored_status = rp.get("status")
            if not restored_status or restored_status == "deleted":
                restored_status = "published"
            rp["status"] = restored_status
            row.status = restored_status
            payload["resource_payload"] = rp
            row.target_profile = payload
            flag_modified(row, "target_profile")
            db.flush()
            return LearningResource.model_validate(rp)

    def permanent_delete_resource(self, user_id: UUID, resource_id: UUID) -> bool:
        from sqlalchemy import delete, text, update
        with _safe_session() as db:
            row = db.get(LearningResourceModel, resource_id)
            if not row or row.user_id != user_id or row.deleted_at is None:
                return False
            db.execute(delete(ResourceVersion).where(ResourceVersion.resource_id == resource_id))
            db.execute(update(LearningPathNodeModel).where(LearningPathNodeModel.resource_id == resource_id).values(resource_id=None))
            db.execute(update(LearningRecordModel).where(LearningRecordModel.resource_id == resource_id).values(resource_id=None))
            db.execute(update(RecommendationRecord).where(RecommendationRecord.resource_id == resource_id).values(resource_id=None))
            db.execute(text("UPDATE media_asset SET resource_id = NULL WHERE resource_id = :rid"), {"rid": resource_id})
            db.delete(row)
            return True

    def save_resource(self, resource: LearningResource) -> LearningResource:
        with _safe_session() as db:
            db.add(
                LearningResourceModel(
                    id=resource.resource_id,
                    user_id=resource.user_id,
                    conversation_id=resource.conversation_id,
                    title=resource.title,
                    resource_type=resource.resource_type.value if hasattr(resource.resource_type, "value") else str(resource.resource_type),
                    content_summary=(resource.content or "")[:300],
                    difficulty_level=resource.difficulty,
                    target_profile={"resource_payload": resource.model_dump(mode="json")},
                    status=resource.status.value if hasattr(resource.status, "value") else str(resource.status),
                    quality_score=resource.quality_score,
                )
            )
            db.flush()
            db.add(ResourceVersion(
                resource_id=resource.resource_id,
                version_no=1,
                content=resource.content or "",
                model_name=get_settings().model_provider,
                generation_params=resource.metadata or {},
                status="active",
            ))
        return resource

    def record_resource_usage(self, user_id: UUID, resource_id: UUID, kind: str) -> dict:
        from sqlalchemy.orm.attributes import flag_modified
        with _safe_session() as db:
            row = db.get(LearningResourceModel, resource_id)
            if not row or row.user_id != user_id or row.deleted_at is not None:
                return {}
            payload = dict(row.target_profile or {})
            rp = dict(payload.get("resource_payload") or {})
            meta = dict(rp.get("metadata") or {})
            usage = dict(meta.get("usage") or {})
            usage[kind] = int(usage.get(kind, 0)) + 1
            usage["last_used_at"] = now_iso()
            meta["usage"] = usage
            rp["metadata"] = meta
            payload["resource_payload"] = rp
            row.target_profile = payload
            flag_modified(row, "target_profile")
            return usage

    def get_resource_by_share_token(self, token: str) -> Optional[LearningResource]:
        if not token:
            return None
        with SessionLocal() as db:
            rows = db.scalars(
                select(LearningResourceModel).where(LearningResourceModel.deleted_at.is_(None))
            ).all()
            for row in rows:
                rp = (row.target_profile or {}).get("resource_payload") or {}
                meta = rp.get("metadata") or {}
                if meta.get("share_token") == token:
                    return LearningResource.model_validate(rp)
        return None

    def append_audit_log(self, user_id: UUID, action: str, detail: Optional[dict] = None) -> None:
        with _safe_session() as db:
            db.add(ProfileEventModel(
                user_id=user_id,
                event_type="audit_log",
                event_payload={"action": action, "detail": detail or {}},
                confidence=1.0,
                source_type="audit",
                status="applied",
            ))

    def list_audit_logs(self, user_id: UUID, limit: int = 50) -> List[dict]:
        events = self.list_events_by_type(user_id, "audit_log", limit)
        out = []
        for ev in events:
            payload = ev.get("event_payload") or {}
            created = ev.get("created_at")
            out.append({
                "id": str(ev.get("id")) if ev.get("id") else None,
                "action": payload.get("action"),
                "detail": payload.get("detail") or {},
                "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
            })
        return out

    def append_user_record(self, user_id: UUID, kind: str, payload: dict) -> None:
        with _safe_session() as db:
            db.add(ProfileEventModel(
                user_id=user_id,
                event_type=f"record:{kind}",
                event_payload=payload,
                confidence=1.0,
                source_type="record",
                status="applied",
            ))

    def list_user_records(self, user_id: UUID, kind: str, limit: int = 500) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(ProfileEventModel)
                .where(ProfileEventModel.user_id == user_id, ProfileEventModel.event_type == f"record:{kind}")
                .order_by(ProfileEventModel.created_at)
            ).all()
            items = [dict(r.event_payload or {}) for r in rows]
            return items[-limit:]

    def update_resource(self, user_id: UUID, resource_id: UUID, updates: dict) -> Optional[LearningResource]:
        from sqlalchemy.orm.attributes import flag_modified
        with _safe_session() as db:
            row = db.get(LearningResourceModel, resource_id)
            if not row or row.user_id != user_id or row.deleted_at is not None:
                return None
            payload = dict(row.target_profile or {})
            rp = dict(payload.get("resource_payload") or {})
            if updates.get("title") is not None:
                row.title = updates["title"]
                rp["title"] = updates["title"]
            if updates.get("status") is not None:
                row.status = updates["status"]
                rp["status"] = updates["status"]
            if updates.get("difficulty") is not None:
                row.difficulty_level = updates["difficulty"]
                rp["difficulty"] = updates["difficulty"]
            if updates.get("knowledge_point") is not None:
                rp["knowledge_point"] = updates["knowledge_point"]
            if updates.get("quality_score") is not None:
                row.quality_score = updates["quality_score"]
                rp["quality_score"] = updates["quality_score"]
            if updates.get("tags") is not None:
                meta = dict(rp.get("metadata") or {})
                meta["tags"] = updates["tags"]
                rp["metadata"] = meta
            if isinstance(updates.get("metadata_patch"), dict):
                meta = dict(rp.get("metadata") or {})
                meta.update(updates["metadata_patch"])
                rp["metadata"] = meta
            for key in ("folder", "favorite", "pinned", "workspace"):
                if key in updates and updates.get(key) is not None:
                    meta = dict(rp.get("metadata") or {})
                    meta[key] = updates[key]
                    rp["metadata"] = meta
            payload["resource_payload"] = rp
            row.target_profile = payload
            flag_modified(row, "target_profile")
            db.flush()
            return LearningResource.model_validate(rp)

    def get_resource_versions(self, resource_id: UUID) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(ResourceVersion)
                .where(ResourceVersion.resource_id == resource_id)
                .order_by(desc(ResourceVersion.version_no))
            ).all()
            out = []
            for r in rows:
                content = r.content or ""
                out.append({
                    "version_no": r.version_no,
                    "status": r.status,
                    "model_name": r.model_name,
                    "char_count": len(content),
                    "preview": content[:200],
                    "content": content,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                })
            return out

    def search_user_resource_ids(self, user_id: UUID, keyword: str) -> set:
        kw = keyword.lower()
        ids = set()
        with SessionLocal() as db:
            rows = db.scalars(
                select(LearningResourceModel).where(
                    LearningResourceModel.user_id == user_id,
                    LearningResourceModel.deleted_at.is_(None),
                )
            ).all()
            for row in rows:
                payload = row.target_profile or {}
                rp = payload.get("resource_payload") or {}
                tags = list((rp.get("metadata") or {}).get("tags", []) or [])
                hay = " ".join([
                    row.title or "",
                    str(rp.get("knowledge_point") or ""),
                    str(rp.get("content") or ""),
                    " ".join(str(t) for t in tags),
                ]).lower()
                if kw in hay:
                    ids.add(str(row.id))
        return ids

    def add_resource_version(self, user_id: UUID, resource_id: UUID, new_resource: LearningResource) -> Optional[LearningResource]:
        from sqlalchemy.orm.attributes import flag_modified
        with _safe_session() as db:
            row = db.get(LearningResourceModel, resource_id)
            if not row or row.user_id != user_id or row.deleted_at is not None:
                return None
            old_version = row.current_version or 1
            next_version = old_version + 1
            payload = dict(row.target_profile or {})
            rp = dict(payload.get("resource_payload") or {})
            new_data = new_resource.model_dump(mode="json")
            new_data["resource_id"] = str(resource_id)
            new_data["user_id"] = str(user_id)
            new_data["title"] = rp.get("title") or new_data.get("title")
            new_data["status"] = row.status
            rp.update(new_data)
            payload["resource_payload"] = rp
            row.target_profile = payload
            row.current_version = next_version
            row.content_summary = (rp.get("content") or "")[:300]
            if rp.get("quality_score") is not None:
                row.quality_score = rp.get("quality_score")
            flag_modified(row, "target_profile")
            db.add(ResourceVersion(
                resource_id=resource_id,
                version_no=next_version,
                content=rp.get("content") or "",
                model_name=get_settings().model_provider,
                generation_params=rp.get("metadata") or {},
                change_reason="regenerate",
                status="active",
            ))
            db.flush()
            return LearningResource.model_validate(rp)

    def emit_event(self, user_id: UUID, event_type: str, event_payload: dict, confidence: float, source_type: str = "agent", source_id: Optional[UUID] = None) -> UUID:
        with _safe_session() as db:
            row = ProfileEventModel(
                user_id=user_id,
                event_type=event_type,
                event_payload=event_payload,
                confidence=confidence,
                source_type=source_type,
                source_id=source_id,
                status="pending",
            )
            db.add(row)
            db.flush()
            return row.id

    def list_pending_events(self, user_id: UUID, limit: int = 20) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(ProfileEventModel)
                .where(ProfileEventModel.user_id == user_id, ProfileEventModel.status == "pending")
                .order_by(ProfileEventModel.created_at)
                .limit(limit)
            ).all()
            return [
                {
                    "id": row.id,
                    "event_type": row.event_type,
                    "event_payload": row.event_payload,
                    "confidence": float(row.confidence),
                    "source_type": row.source_type,
                    "source_id": row.source_id,
                }
                for row in rows
            ]

    def list_events_by_type(self, user_id: UUID, event_type: str, limit: int = 50) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(ProfileEventModel)
                .where(ProfileEventModel.user_id == user_id, ProfileEventModel.event_type == event_type)
                .order_by(desc(ProfileEventModel.created_at))
                .limit(limit)
            ).all()
            return [
                {
                    "id": row.id,
                    "event_type": row.event_type,
                    "event_payload": row.event_payload,
                    "confidence": float(row.confidence),
                    "source_type": row.source_type,
                    "source_id": row.source_id,
                    "created_at": row.created_at,
                }
                for row in rows
            ]

    _REVIEW_CARD_EVENT = "review_card"

    def save_review_card(self, user_id: UUID, knowledge_point: str, card_data: dict) -> None:
        with _safe_session() as db:
            db.add(ProfileEventModel(
                user_id=user_id,
                event_type=self._REVIEW_CARD_EVENT,
                event_payload={"knowledge_point": knowledge_point, "sr_card": card_data},
                confidence=1.0,
                source_type="review",
                status="applied",
            ))

    def list_review_cards(self, user_id: UUID) -> Dict[str, dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(ProfileEventModel)
                .where(ProfileEventModel.user_id == user_id, ProfileEventModel.event_type == self._REVIEW_CARD_EVENT)
                .order_by(ProfileEventModel.created_at)
            ).all()
            cards: Dict[str, dict] = {}
            for row in rows:
                payload = row.event_payload or {}
                kp = payload.get("knowledge_point")
                card = payload.get("sr_card") if isinstance(payload, dict) else None
                if kp and isinstance(card, dict):
                    cards[kp] = card
            return cards

    def update_event_status(self, event_id: UUID, status: str, error_message: Optional[str] = None) -> None:
        with _safe_session() as db:
            row = db.get(ProfileEventModel, event_id)
            if row:
                row.status = status
                row.error_message = error_message
                if status == "applied":
                    row.applied_at = datetime.now(timezone.utc)

    def save_profile_and_update_event(
        self, profile: StudentProfile, event_id: UUID, event_status: str = "applied", error_message: Optional[str] = None
    ) -> StudentProfile:
        """Atomically save profile and update event status in a single transaction."""
        with _safe_session() as db:
            # Save profile
            latest = db.scalar(
                select(StudentProfileModel)
                .where(StudentProfileModel.user_id == profile.user_id)
                .order_by(desc(StudentProfileModel.profile_version))
                .with_for_update()
                .limit(1)
            )
            next_version = (latest.profile_version + 1) if latest else 1
            new_id = uuid4()
            row = StudentProfileModel(
                id=new_id,
                user_id=profile.user_id,
                profile_json=profile.model_dump(mode="json"),
                profile_version=next_version,
                completeness_score=profile.completeness_score,
                confidence_score=profile.confidence_score,
                updated_by=profile.dynamic_update.update_source,
            )
            db.add(row)
            if latest:
                db.add(
                    StudentProfileHistory(
                        profile_id=latest.id,
                        feature_name="student_profile",
                        old_value=latest.profile_json,
                        new_value=profile.model_dump(mode="json"),
                        change_reason=profile.dynamic_update.update_reason,
                        source_type="agent",
                        confidence_score=profile.confidence_score,
                    )
                )
            db.flush()

            # Update event status in the same transaction
            event_row = db.get(ProfileEventModel, event_id)
            if event_row:
                event_row.status = event_status
                event_row.error_message = error_message
                if event_status == "applied":
                    event_row.applied_at = datetime.now(timezone.utc)

        return profile.model_copy(update={"profile_id": new_id, "version": next_version})

    def save_assessment_snapshot(self, user_id: UUID, data: dict) -> dict:
        with _safe_session() as db:
            record = AssessmentSnapshotModel(
                user_id=user_id,
                mastery_score=data["mastery_score"],
                confidence=data["confidence"],
                stage=data.get("stage", "unknown"),
                weak_point_count=data.get("weak_point_count", 0),
                weak_topics=data.get("weak_topics", []),
            )
            db.add(record)
            db.flush()
            db.refresh(record)
            return {
                "id": str(record.id),
                "user_id": str(user_id),
                "mastery_score": float(record.mastery_score),
                "confidence": float(record.confidence),
                "stage": record.stage,
                "weak_point_count": record.weak_point_count,
                "weak_topics": record.weak_topics or [],
                "created_at": record.created_at.isoformat() if record.created_at else None,
            }

    def list_assessment_history(self, user_id: UUID, limit: int = 20) -> List[dict]:
        with SessionLocal() as db:
            rows = db.scalars(
                select(AssessmentSnapshotModel)
                .where(AssessmentSnapshotModel.user_id == user_id)
                .order_by(desc(AssessmentSnapshotModel.created_at))
                .limit(limit)
            ).all()
            return [
                {
                    "id": str(r.id),
                    "mastery_score": float(r.mastery_score),
                    "confidence": float(r.confidence),
                    "stage": r.stage,
                    "weak_point_count": r.weak_point_count,
                    "weak_topics": r.weak_topics or [],
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ]


class AutoSwitchRepository:
    def __init__(self) -> None:
        backend = get_settings().repository_backend
        self.delegate: VerticalLoopRepository = InMemoryVerticalLoopRepository() if backend == "memory" else PostgresVerticalLoopRepository()

    def _run(self, method: str, *args, **kwargs):
        return getattr(self.delegate, method)(*args, **kwargs)

    def get_user_by_username(self, username: str) -> Optional[UserDTO]:
        return self._run("get_user_by_username", username)

    def get_default_user(self) -> UserDTO:
        return self._run("get_default_user")

    def get_profile(self, user_id: UUID) -> Optional[StudentProfile]:
        return self._run("get_profile", user_id)

    def get_profile_by_id(self, profile_id: UUID) -> Optional[StudentProfile]:
        return self._run("get_profile_by_id", profile_id)

    def get_profile_versions(self, user_id: UUID) -> List[StudentProfile]:
        return self._run("get_profile_versions", user_id)

    def get_latest_profile_version(self, user_id: UUID) -> Optional[int]:
        return self._run("get_latest_profile_version", user_id)

    def save_profile(self, profile: StudentProfile) -> StudentProfile:
        return self._run("save_profile", profile)

    def snapshot_profile(self, user_id: UUID) -> StudentProfile:
        return self._run("snapshot_profile", user_id)

    def save_profile_in_place(self, profile_id: UUID, profile: StudentProfile) -> StudentProfile:
        return self._run("save_profile_in_place", profile_id, profile)

    def merge_conversation_profile(self, conversation_profile_id: UUID, user_id: UUID) -> Optional[StudentProfile]:
        return self._run("merge_conversation_profile", conversation_profile_id, user_id)

    def create_path(self, user_id: UUID, goal: str, subject: str, base_agent_id: Optional[UUID] = None) -> LearningPath:
        return self._run("create_path", user_id, goal, subject, base_agent_id)

    def get_path(self, user_id: UUID) -> Optional[LearningPath]:
        return self._run("get_path", user_id)

    def complete_path_node(self, user_id: UUID, node_id: UUID) -> Optional[LearningPath]:
        return self._run("complete_path_node", user_id, node_id)

    def start_learning_node(self, user_id: UUID, knowledge_point: str) -> Optional[LearningPath]:
        return self._run("start_learning_node", user_id, knowledge_point)

    def create_workflow(self, user_id: UUID, input_payload: Optional[dict] = None, emit_progress=None) -> AgentWorkflow:
        return self._run("create_workflow", user_id, input_payload, emit_progress=emit_progress)

    def get_workflow(self, workflow_id: UUID) -> Optional[AgentWorkflow]:
        return self._run("get_workflow", workflow_id)

    def list_user_workflows(self, user_id: UUID, limit: int = 50) -> List[dict]:
        return self._run("list_user_workflows", user_id, limit)

    def get_workflow_input(self, workflow_id: UUID) -> Optional[dict]:
        return self._run("get_workflow_input", workflow_id)

    def create_resource(self, user_id: UUID, knowledge_point: str, resource_type: ResourceType, difficulty: str, base_agent_id: Optional[UUID] = None, conversation_id: Optional[UUID] = None) -> LearningResource:
        return self._run("create_resource", user_id, knowledge_point, resource_type, difficulty, base_agent_id, conversation_id)

    def get_resource(self, resource_id: UUID) -> Optional[LearningResource]:
        return self._run("get_resource", resource_id)

    def create_recommendations(self, user_id: UUID) -> List[Recommendation]:
        return self._run("create_recommendations", user_id)

    def get_recommendations(self, user_id: UUID) -> List[Recommendation]:
        return self._run("get_recommendations", user_id)

    def get_pending_suggestions(self, user_id: UUID) -> List[dict]:
        return self._run("get_pending_suggestions", user_id)

    def consume_suggested_generation(self, user_id: UUID, rec: dict) -> None:
        return self._run("consume_suggested_generation", user_id, rec)

    def save_learning_record(self, record: LearningRecordCreate) -> Optional[UUID]:
        return self._run("save_learning_record", record)

    def list_learning_records(self, user_id: UUID) -> List[dict]:
        return self._run("list_learning_records", user_id)

    def list_questions(self, knowledge_point: Optional[str] = None, question_type: Optional[str] = None, subject: Optional[str] = None, difficulty: Optional[str] = None) -> List[dict]:
        return self._run("list_questions", knowledge_point, question_type, subject, difficulty)

    def get_question(self, question_id: UUID) -> Optional[dict]:
        return self._run("get_question", question_id)

    def save_question(self, data: dict) -> dict:
        return self._run("save_question", data)

    def delete_question(self, question_id: UUID) -> bool:
        return self._run("delete_question", question_id)

    def update_question(self, question_id: UUID, updates: dict) -> Optional[dict]:
        return self._run("update_question", question_id, updates)

    def save_answer_record(self, data: dict) -> dict:
        return self._run("save_answer_record", data)

    def get_user_answer_history(self, user_id: UUID, question_id: Optional[UUID] = None, limit: int = 200) -> List[dict]:
        return self._run("get_user_answer_history", user_id, question_id, limit)

    def list_user_resources(self, user_id: UUID) -> List[dict]:
        return self._run("list_user_resources", user_id)

    def delete_resource(self, user_id: UUID, resource_id: UUID) -> bool:
        return self._run("delete_resource", user_id, resource_id)

    def list_deleted_resources(self, user_id: UUID) -> List[dict]:
        return self._run("list_deleted_resources", user_id)

    def restore_resource(self, user_id: UUID, resource_id: UUID) -> Optional[LearningResource]:
        return self._run("restore_resource", user_id, resource_id)

    def permanent_delete_resource(self, user_id: UUID, resource_id: UUID) -> bool:
        return self._run("permanent_delete_resource", user_id, resource_id)

    def save_resource(self, resource: LearningResource) -> LearningResource:
        return self._run("save_resource", resource)

    def record_resource_usage(self, user_id: UUID, resource_id: UUID, kind: str) -> dict:
        return self._run("record_resource_usage", user_id, resource_id, kind)

    def get_resource_by_share_token(self, token: str) -> Optional[LearningResource]:
        return self._run("get_resource_by_share_token", token)

    def append_audit_log(self, user_id: UUID, action: str, detail: Optional[dict] = None) -> None:
        return self._run("append_audit_log", user_id, action, detail)

    def list_audit_logs(self, user_id: UUID, limit: int = 50) -> List[dict]:
        return self._run("list_audit_logs", user_id, limit)

    def append_user_record(self, user_id: UUID, kind: str, payload: dict) -> None:
        return self._run("append_user_record", user_id, kind, payload)

    def list_user_records(self, user_id: UUID, kind: str, limit: int = 500) -> List[dict]:
        return self._run("list_user_records", user_id, kind, limit)

    def update_resource(self, user_id: UUID, resource_id: UUID, updates: dict) -> Optional[LearningResource]:
        return self._run("update_resource", user_id, resource_id, updates)

    def get_resource_versions(self, resource_id: UUID) -> List[dict]:
        return self._run("get_resource_versions", resource_id)

    def search_user_resource_ids(self, user_id: UUID, keyword: str) -> set:
        return self._run("search_user_resource_ids", user_id, keyword)

    def add_resource_version(self, user_id: UUID, resource_id: UUID, new_resource: LearningResource) -> Optional[LearningResource]:
        return self._run("add_resource_version", user_id, resource_id, new_resource)

    def emit_event(self, user_id: UUID, event_type: str, event_payload: dict, confidence: float, source_type: str = "agent", source_id: Optional[UUID] = None) -> UUID:
        return self._run("emit_event", user_id, event_type, event_payload, confidence, source_type=source_type, source_id=source_id)

    def list_pending_events(self, user_id: UUID, limit: int = 20) -> List[dict]:
        return self._run("list_pending_events", user_id, limit)

    def list_events_by_type(self, user_id: UUID, event_type: str, limit: int = 50) -> List[dict]:
        return self._run("list_events_by_type", user_id, event_type, limit)

    def save_review_card(self, user_id: UUID, knowledge_point: str, card_data: dict) -> None:
        return self._run("save_review_card", user_id, knowledge_point, card_data)

    def list_review_cards(self, user_id: UUID) -> Dict[str, dict]:
        return self._run("list_review_cards", user_id)

    def update_event_status(self, event_id: UUID, status: str, error_message: Optional[str] = None) -> None:
        return self._run("update_event_status", event_id, status, error_message)

    def save_profile_and_update_event(
        self, profile: StudentProfile, event_id: UUID, event_status: str = "applied", error_message: Optional[str] = None
    ) -> StudentProfile:
        return self._run("save_profile_and_update_event", profile, event_id, event_status, error_message)

    def save_assessment_snapshot(self, user_id: UUID, data: dict) -> dict:
        return self._run("save_assessment_snapshot", user_id, data)

    def list_assessment_history(self, user_id: UUID, limit: int = 20) -> List[dict]:
        return self._run("list_assessment_history", user_id, limit)


repository: VerticalLoopRepository = AutoSwitchRepository()

from __future__ import annotations

from typing import Dict, List, Optional

import logging
import threading
import time
from collections.abc import Callable
from uuid import UUID
from uuid import uuid4
import socket
from urllib.parse import urlparse

from app.core.config import get_settings
from app.core.enums import ResourceStatus, ResourceType
from app.db.models import LearningResourceModel, ResourceVersion
from app.repositories.vertical_loop_repository import repository, _safe_session
from app.schemas.resource import (
    AsyncResourceGenerateResponse,
    AsyncTaskStatusResponse,
    LearningResource,
    ResourceGenerateRequest,
    ResourceGenerateResponse,
)

logger = logging.getLogger(__name__)


def _schedule_index(user_id: UUID) -> None:
    try:
        from app.services import resource_index_service

        resource_index_service.schedule_sync(user_id)
    except Exception:
        pass

# Local cache for fallback task results when Celery/Redis is unavailable
_fallback_results: Dict[str, dict] = {}
_fallback_lock = threading.Lock()
_FALLBACK_MAX_SIZE = 100
_FALLBACK_TTL_SECONDS = 3600  # 1 hour


def _cleanup_fallback_results() -> None:
    """Remove expired entries and enforce max-size (must be called under lock)."""
    now = time.monotonic()
    expired = [k for k, v in _fallback_results.items() if now - v.get("_created_at", 0) > _FALLBACK_TTL_SECONDS]
    for k in expired:
        del _fallback_results[k]
    # If still over max, remove oldest entries
    while len(_fallback_results) > _FALLBACK_MAX_SIZE:
        oldest = min(_fallback_results, key=lambda k: _fallback_results[k].get("_created_at", 0))
        del _fallback_results[oldest]


def _redis_available() -> bool:
    parsed = urlparse(get_settings().redis_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def generate_resources(
    request: ResourceGenerateRequest,
    emit_progress: Optional[Callable[[dict], None]] = None,
) -> ResourceGenerateResponse:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def emit(payload: dict) -> None:
        if emit_progress is not None:
            emit_progress(payload)

    workflow = repository.create_workflow(
        request.user_id,
        {
            "subject": request.subject,
            "knowledge_point": request.knowledge_point,
            "resource_types": [resource_type.value for resource_type in request.resource_types],
            "difficulty": request.difficulty,
            "base_agent_id": str(request.base_agent_id) if request.base_agent_id else None,
        },
        emit_progress=emit_progress,
    )

    total = len(request.resource_types)
    resources: List[LearningResource] = [None] * total  # type: ignore

    def _generate_one(idx: int, resource_type):
        """Generate a single resource (runs in thread pool)."""
        try:
            resource = repository.create_resource(
                user_id=request.user_id,
                knowledge_point=request.knowledge_point,
                resource_type=resource_type,
                difficulty=request.difficulty,
                base_agent_id=request.base_agent_id,
            )
            wf_id = str(workflow.workflow_id)
            resource = resource.model_copy(update={"metadata": {**(resource.metadata or {}), "workflow_id": wf_id}})
            try:
                updated = repository.update_resource(request.user_id, resource.resource_id, {"metadata_patch": {"workflow_id": wf_id}})
                if updated is not None:
                    resource = updated
            except Exception:
                logger.debug("Failed to attach workflow_id to resource %s", resource.resource_id, exc_info=True)
            return idx, resource_type, resource
        except Exception as exc:
            logger.error("Resource generation failed for %s: %s", resource_type.value, exc)
            resource = LearningResource(
                resource_id=uuid4(),
                user_id=request.user_id,
                knowledge_point=request.knowledge_point,
                resource_type=resource_type,
                title=f"{request.knowledge_point} - {resource_type.value}",
                difficulty=request.difficulty,
                content=f"生成失败：{exc}",
                recommendation_reason="生成异常",
                generated_by="error",
                quality_score=0.0,
                status=ResourceStatus.FAILED,
                metadata={"error": str(exc)},
            )
            return idx, resource_type, resource

    # Parallel generation with ThreadPoolExecutor
    max_workers = min(total, 4)  # Up to 4 concurrent generations
    emit({
        "agent_name": "resource_planner",
        "stage": "resource_generate",
        "status": "running",
        "progress": 20,
        "hint": f"并行生成 {total} 种资源（{max_workers} 线程）...",
    })

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_generate_one, idx, rt): (idx, rt)
            for idx, rt in enumerate(request.resource_types)
        }
        completed = 0
        for future in as_completed(futures):
            idx, resource_type, resource = future.result()
            resources[idx] = resource
            completed += 1
            pct = int(20 + 60 * (completed / max(total, 1)))
            is_failed = getattr(resource, "status", None) == ResourceStatus.FAILED
            emit({
                "agent_name": resource_type.value,
                "stage": "resource_generate",
                "status": "error" if is_failed else "done",
                "progress": pct,
                "hint": f"{resource_type.value} 生成失败。" if is_failed else f"{resource_type.value} 已生成完成（{completed}/{total}）。",
                "data": {"resource": resource.model_dump(mode="json")},
            })

    repository.create_recommendations(request.user_id)
    emit({
        "agent_name": "recommendation_agent",
        "stage": "recommendation_generate",
        "status": "done",
        "progress": 100,
        "hint": "推荐 Agent 已完成资源排序与推送。",
    })
    first_task_id = workflow.tasks[0].task_id if workflow.tasks else str(uuid4())
    _schedule_index(request.user_id)
    return ResourceGenerateResponse(
        workflow_id=workflow.workflow_id,
        task_id=first_task_id,
        status=workflow.status,
        resources=[r for r in resources if r is not None],
    )


def get_resource(resource_id: UUID) -> Optional[LearningResource]:
    return repository.get_resource(resource_id)


def derive_resources(
    user_id: UUID,
    resource_id: UUID,
    resource_types: List[str],
    difficulty: Optional[str] = None,
) -> Optional[List[LearningResource]]:
    """Generate new resources derived from an existing resource (its content is injected as RAG context)."""
    from app.services import agent_runtime

    source = repository.get_resource(resource_id)
    if source is None or source.user_id != user_id:
        return None
    profile = repository.get_profile(user_id)
    subject = (
        profile.learning_goal.target_course
        if profile and profile.learning_goal.target_course
        else ((source.metadata or {}).get("subject") or "通用")
    )
    valid_diffs = {"beginner", "easy", "medium", "hard", "advanced"}
    eff_diff = difficulty if difficulty in valid_diffs else (source.difficulty if source.difficulty in valid_diffs else "medium")
    knowledge_point = source.knowledge_point or source.title
    extra_context = {
        "title": f"来源资源：{source.title}",
        "content": (source.content or "")[:2500],
        "source": "derived_resource",
        "source_type": "resource",
        "chunk_id": f"resource:{resource_id}",
        "score": 1.0,
    }
    results: List[LearningResource] = []
    for rt_raw in resource_types:
        try:
            rt = rt_raw if isinstance(rt_raw, ResourceType) else ResourceType(rt_raw)
        except ValueError:
            continue
        try:
            built = agent_runtime.build_learning_resource(
                user_id, subject, knowledge_point, rt, eff_diff, profile, extra_context=extra_context
            )
        except Exception as exc:
            logger.error("Derive generation failed for %s: %s", rt.value, exc)
            continue
        meta = dict(built.metadata or {})
        meta["derived_from"] = str(resource_id)
        meta["source_type"] = "generated"
        meta["workspace"] = (source.metadata or {}).get("workspace") or ""
        built = built.model_copy(update={"metadata": meta})
        repository.save_resource(built)
        repository.record_resource_usage(user_id, built.resource_id, "derived_from")
        results.append(built)
    if results:
        repository.record_resource_usage(user_id, resource_id, "derived")
        _schedule_index(user_id)
    return results


def create_user_resource(
    user_id: UUID,
    title: str,
    content: str,
    resource_type: str = "document",
    filename: str = "upload",
    extra_metadata: Optional[dict] = None,
) -> LearningResource:
    resource_id = uuid4()
    try:
        rt = ResourceType(resource_type)
    except ValueError:
        rt = ResourceType.DOCUMENT
    # LLM 快速质量评估
    quality_score = 0.5  # 默认中等
    try:
        from app.services.model_gateway import generate_json
        eval_prompt = (
            f"请对以下学习资源的质量打分（0-100的整数），评估维度：内容完整性、知识准确性、学习价值。\n"
            f"标题：{title}\n类型：{resource_type}\n内容前500字：\n{content[:500]}\n"
            f'只返回JSON：{{"score": 整数}}'
        )
        eval_result = generate_json(eval_prompt, required_keys=["score"])
        raw = int(eval_result.get("score", 50))
        quality_score = max(0.1, min(1.0, raw / 100))
    except Exception:
        logger.warning("Quality assessment failed for '%s', using default score", title, exc_info=True)

    metadata = {"filename": filename, "source_type": "upload"}
    if extra_metadata:
        metadata.update(extra_metadata)
    resource = LearningResource(
        resource_id=resource_id,
        user_id=user_id,
        knowledge_point=title,
        resource_type=rt,
        title=title,
        difficulty="custom",
        content=content,
        recommendation_reason="用户上传",
        generated_by="user_upload",
        quality_score=quality_score,
        status=ResourceStatus.PUBLISHED,
        metadata=metadata,
    )
    if get_settings().repository_backend == "memory":
        from app.repositories.mock_store import store
        store.resources[resource.resource_id] = resource
        _schedule_index(user_id)
        return resource
    with _safe_session() as db:
        db.add(
            LearningResourceModel(
                id=resource_id,
                user_id=user_id,
                title=title,
                resource_type=rt.value,
                content_summary=content[:300],
                difficulty_level="custom",
                target_profile={"resource_payload": resource.model_dump(mode="json")},
                status=ResourceStatus.PUBLISHED.value,
                quality_score=quality_score,
            )
        )
        db.flush()
        db.add(
            ResourceVersion(
                resource_id=resource_id,
                version_no=1,
                content=content,
                change_reason="用户上传",
            )
        )
    _schedule_index(user_id)
    return resource


def create_manual_resource(
    user_id: UUID,
    title: str,
    content: str,
    resource_type: str = "document",
    knowledge_point: str = "",
    folder: str = "",
    workspace: str = "",
) -> LearningResource:
    """Create a user-authored resource (e.g. from a note template)."""
    try:
        rt = ResourceType(resource_type)
    except ValueError:
        rt = ResourceType.DOCUMENT
    resource = LearningResource(
        resource_id=uuid4(),
        user_id=user_id,
        knowledge_point=(knowledge_point or title).strip(),
        resource_type=rt,
        title=title,
        difficulty="custom",
        content=content,
        recommendation_reason="用户手动创建",
        generated_by="user_manual",
        quality_score=0.6,
        status=ResourceStatus.PUBLISHED,
        metadata={"source_type": "manual", "folder": folder.strip(), "workspace": workspace.strip()},
    )
    repository.save_resource(resource)
    _schedule_index(user_id)
    return resource


def enqueue_resource_generation(request: ResourceGenerateRequest) -> AsyncResourceGenerateResponse:
    if not _redis_available():
        # Fall back to sync generation in a background thread
        task_id = f"local-fallback-{uuid4()}"
        now = time.monotonic()
        with _fallback_lock:
            _cleanup_fallback_results()
            _fallback_results[task_id] = {"status": "pending", "result": None, "_created_at": now}

        def _run_sync():
            with _fallback_lock:
                _fallback_results[task_id] = {"status": "running", "result": None, "_created_at": now}
            try:
                response = generate_resources(request)
                with _fallback_lock:
                    _fallback_results[task_id] = {
                        "status": "done",
                        "result": response.model_dump(mode="json"),
                        "_created_at": now,
                    }
            except Exception as exc:
                logger.error("Sync fallback generation failed: %s", exc)
                with _fallback_lock:
                    _fallback_results[task_id] = {
                        "status": "failed",
                        "result": {"message": str(exc), "error": str(exc)},
                        "_created_at": now,
                    }

        threading.Thread(target=_run_sync, daemon=True).start()
        return AsyncResourceGenerateResponse(
            celery_task_id=task_id,
            status="queued",
            message="资源生成任务已提交（本地同步模式）",
        )
    from app.tasks.agent_tasks import generate_resources_task

    task = generate_resources_task.delay(request.model_dump(mode="json"))
    return AsyncResourceGenerateResponse(
        celery_task_id=task.id,
        status="queued",
        message="资源生成任务已进入 Celery 队列",
    )


def get_async_generation_status(celery_task_id: str) -> AsyncTaskStatusResponse:
    if celery_task_id.startswith("local-fallback-"):
        with _fallback_lock:
            entry = _fallback_results.get(celery_task_id)
        if not entry:
            if celery_task_id.startswith("local-fallback-"):
                return AsyncTaskStatusResponse(
                    celery_task_id=celery_task_id,
                    status="broker_unavailable",
                    result={"message": "Redis/Celery broker unavailable; local fallback task was not found."},
                )
            return AsyncTaskStatusResponse(
                celery_task_id=celery_task_id,
                status="unknown",
                result={"message": "任务不存在"},
            )
        return AsyncTaskStatusResponse(
            celery_task_id=celery_task_id,
            status=entry["status"],
            result=entry["result"],
        )
    try:
        from celery.result import AsyncResult
        from app.tasks.celery_app import celery_app

        result = AsyncResult(celery_task_id, app=celery_app)
        payload = result.result if result.ready() and isinstance(result.result, dict) else None
        return AsyncTaskStatusResponse(
            celery_task_id=celery_task_id,
            status=result.status.lower(),
            result=payload,
        )
    except Exception as exc:
        return AsyncTaskStatusResponse(
            celery_task_id=celery_task_id,
            status="error",
            result={"message": f"Celery 任务状态查询失败：{exc}"},
        )

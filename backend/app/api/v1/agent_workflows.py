from __future__ import annotations

from typing import List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.api.deps import get_current_user
from app.core.response import ApiResponse, success
from app.schemas.auth import UserDTO
from app.schemas.workflow import AgentEvent, AgentWorkflow
from app.services import workflow_service

router = APIRouter()

_auth = [Depends(get_current_user)]


def _get_owned_workflow(workflow_id: UUID, current_user: UserDTO) -> AgentWorkflow:
    workflow = workflow_service.get_workflow(workflow_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if workflow.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    return workflow


@router.get("", response_model=ApiResponse[List[dict]], dependencies=_auth)
def list_workflows(limit: int = 50, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[List[dict]]:
    safe_limit = max(1, min(100, limit))
    return success(workflow_service.list_workflows(current_user.id, safe_limit))


@router.get("/{workflow_id}", response_model=ApiResponse[AgentWorkflow], dependencies=_auth)
def get_workflow(workflow_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[AgentWorkflow]:
    return success(_get_owned_workflow(workflow_id, current_user))


@router.get("/{workflow_id}/logs", response_model=ApiResponse[List[dict]], dependencies=_auth)
def get_workflow_logs(workflow_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[List[dict]]:
    _get_owned_workflow(workflow_id, current_user)
    return success(workflow_service.get_workflow_logs(workflow_id))


@router.get("/{workflow_id}/events", response_model=ApiResponse[List[AgentEvent]], dependencies=_auth)
def get_workflow_events(workflow_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[List[AgentEvent]]:
    _get_owned_workflow(workflow_id, current_user)
    return success(workflow_service.get_workflow_events(workflow_id))


@router.get("/{workflow_id}/checkpoints", response_model=ApiResponse[dict], dependencies=_auth)
def get_workflow_checkpoints(workflow_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    """List persisted LangGraph checkpoints (state snapshots) for a workflow, if enabled."""
    _get_owned_workflow(workflow_id, current_user)
    from app.workflows.langgraph_runtime import _get_app

    app = _get_app()
    checkpointer = getattr(app, "checkpointer", None) if app is not None else None
    if checkpointer is None:
        return success({"enabled": False, "workflow_id": str(workflow_id), "count": 0, "checkpoints": []})

    config = {"configurable": {"thread_id": str(workflow_id)}}
    items = []
    try:
        for tup in checkpointer.list(config):
            metadata = tup.metadata or {}
            checkpoint = tup.checkpoint or {}
            channel_values = checkpoint.get("channel_values", {}) if isinstance(checkpoint, dict) else {}
            items.append({
                "checkpoint_id": checkpoint.get("id") if isinstance(checkpoint, dict) else None,
                "step": metadata.get("step"),
                "source": metadata.get("source"),
                "ts": checkpoint.get("ts") if isinstance(checkpoint, dict) else None,
                "intent": channel_values.get("intent"),
                "completed_steps": channel_values.get("completed_steps", []),
                "errors": len(channel_values.get("errors") or []),
                "next": [w[0] for w in (tup.pending_writes or [])][:5],
            })
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read checkpoints: {exc}")

    return success({
        "enabled": True,
        "workflow_id": str(workflow_id),
        "count": len(items),
        "checkpoints": items,
    })


@router.get("/{workflow_id}/stream", dependencies=_auth)
def stream_workflow(workflow_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> StreamingResponse:
    workflow = _get_owned_workflow(workflow_id, current_user)

    def event_stream():
        for event in workflow.events:
            yield f"event: agent_step\ndata: {event.model_dump_json()}\n\n"
        yield f"event: task_done\ndata: {{\"workflow_id\":\"{workflow_id}\",\"status\":\"success\"}}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")

"""Personal learning tools: task board, study calendar, inspectable memory, learning journal."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.deps import get_current_user
from app.core.response import ApiResponse, success
from app.schemas.auth import UserDTO
from app.services import journal_service, memory_service, task_service

tasks_router = APIRouter()
memory_router = APIRouter()
journal_router = APIRouter()


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    note: str = ""
    knowledge_point: str = ""
    due_date: str = ""
    workspace: str = ""


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    note: Optional[str] = None
    status: Optional[str] = None
    due_date: Optional[str] = None
    knowledge_point: Optional[str] = None
    archived: Optional[bool] = None
    workspace: Optional[str] = None


@tasks_router.get("", response_model=ApiResponse[dict])
def get_tasks(
    include_archived: bool = Query(default=False),
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    tasks = task_service.list_tasks(current_user.id, include_archived=include_archived)
    stats = {
        "total": len(tasks),
        "todo": sum(1 for t in tasks if t.get("status") == "todo"),
        "doing": sum(1 for t in tasks if t.get("status") == "doing"),
        "done": sum(1 for t in tasks if t.get("status") == "done"),
    }
    return success({"tasks": tasks, "stats": stats})


@tasks_router.post("", response_model=ApiResponse[dict])
def add_task(payload: TaskCreate, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    try:
        task = task_service.create_task(
            current_user.id, payload.title, payload.note,
            payload.knowledge_point, payload.due_date, payload.workspace,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return success(task)


@tasks_router.patch("/{task_id}", response_model=ApiResponse[dict])
def patch_task(task_id: str, payload: TaskUpdate, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="没有需要保存的修改")
    try:
        task = task_service.update_task(current_user.id, task_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return success(task)


@tasks_router.delete("/{task_id}", response_model=ApiResponse[dict])
def remove_task(task_id: str, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    if not task_service.delete_task(current_user.id, task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return success({"deleted": True})


@tasks_router.get("/calendar", response_model=ApiResponse[dict])
def get_calendar(
    month: Optional[str] = Query(default=None, description="YYYY-MM"),
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    return success(task_service.get_calendar(current_user.id, month))


@tasks_router.get("/calendar.ics")
def export_calendar_ics(current_user: UserDTO = Depends(get_current_user)) -> Response:
    body = task_service.export_ics(current_user.id)
    return Response(
        content=body.encode("utf-8"),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=autolearning_study_calendar.ics"},
    )


@memory_router.get("", response_model=ApiResponse[dict])
def get_memory(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    return success(memory_service.get_memory(current_user.id))


class MemoryUpdate(BaseModel):
    knowledge_point: str
    note: Optional[str] = None
    hidden: Optional[bool] = None
    pinned: Optional[bool] = None


@memory_router.patch("", response_model=ApiResponse[dict])
def patch_memory(payload: MemoryUpdate, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    try:
        result = memory_service.update_memory(
            current_user.id, payload.knowledge_point,
            note=payload.note, hidden=payload.hidden, pinned=payload.pinned,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return success(result)


@journal_router.get("", response_model=ApiResponse[list])
def get_journal(
    limit: int = Query(default=60, ge=1, le=200),
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[list]:
    return success(journal_service.get_journal(current_user.id, limit))


@journal_router.get("/export")
def export_journal(
    format: str = Query(default="md"),
    current_user: UserDTO = Depends(get_current_user),
) -> Response:
    _ = format
    md = journal_service.export_markdown(current_user.id)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=autolearning_journal.md"},
    )

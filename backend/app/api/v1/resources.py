from __future__ import annotations

import json
from typing import List, Optional, Union
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.deps import get_current_user
from app.core.enums import ResourceStatus, ResourceType
from app.core.response import ApiResponse, success
from app.schemas.auth import UserDTO
from app.schemas.resource import (
    AsyncResourceGenerateResponse,
    AsyncTaskStatusResponse,
    LearningResource,
    ResourceGenerateRequest,
    ResourceGenerateResponse,
)
from app.services import audit_service, diagnostic_agent, grading_service, library_assistant_service, resource_library, resource_service

router = APIRouter()
public_router = APIRouter()


# ── Resource Generation ───────────────────────────────────────────


@router.post("/generate", response_model=ApiResponse[ResourceGenerateResponse])
def generate_resources_sync(
    payload: ResourceGenerateRequest, current_user: UserDTO = Depends(get_current_user)
) -> ApiResponse[ResourceGenerateResponse]:
    payload.user_id = current_user.id
    return success(resource_service.generate_resources(payload))


@router.post("/generate-async", response_model=ApiResponse[AsyncResourceGenerateResponse])
def generate_resources_async(
    payload: ResourceGenerateRequest, current_user: UserDTO = Depends(get_current_user)
) -> ApiResponse[AsyncResourceGenerateResponse]:
    payload.user_id = current_user.id
    return success(resource_service.enqueue_resource_generation(payload))


@router.get("/tasks/{celery_task_id}", response_model=ApiResponse[AsyncTaskStatusResponse])
def get_resource_task_status(
    celery_task_id: str, current_user: UserDTO = Depends(get_current_user)
) -> ApiResponse[AsyncTaskStatusResponse]:
    return success(resource_service.get_async_generation_status(celery_task_id))


class BatchResourceRequest(BaseModel):
    resource_ids: List[UUID]


class QuestionCreate(BaseModel):
    knowledge_point: str
    question_type: str
    stem: str
    options: Union[dict, Optional[list]] = None
    answer: Union[str, dict, Optional[list]] = None
    explanation: Optional[str] = None
    difficulty_level: str = "medium"
    subject: str = ""
    tags: List[str] = []
    status: str = "active"


@router.post("/batch", response_model=ApiResponse[List[LearningResource]])
def batch_get_resources(
    payload: BatchResourceRequest,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[List[LearningResource]]:
    if len(payload.resource_ids) > 50:
        raise HTTPException(status_code=400, detail="单次最多查询50个资源")
    resources = []
    for rid in payload.resource_ids:
        r = resource_service.get_resource(rid)
        if r and r.user_id == current_user.id:
            resources.append(r)
    return success(resources)


class ResourceAssistantRequest(BaseModel):
    message: str = ""
    resource_ids: List[UUID] = []
    history: List[dict] = []


@router.post("/assistant", response_model=ApiResponse[dict])
def resource_assistant(
    payload: ResourceAssistantRequest,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """Resource-library agent assistant: search, overview, summarize, tag suggestions, grounded Q&A."""
    try:
        return success(library_assistant_service.handle_message(
            current_user.id, payload.message, payload.resource_ids, history=payload.history,
        ))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class AssistantConfirmRequest(BaseModel):
    action: str
    resource_ids: List[UUID]
    tag: Optional[str] = None


@router.post("/assistant/confirm", response_model=ApiResponse[dict])
def resource_assistant_confirm(
    payload: AssistantConfirmRequest,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """Execute an assistant-proposed batch action after user confirmation."""
    try:
        return success(library_assistant_service.execute_proposal(
            current_user.id, payload.action, payload.resource_ids, payload.tag
        ))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class EditorActionRequest(BaseModel):
    action: str
    content: Optional[str] = None
    selection: Optional[str] = None


@router.post("/{resource_id}/assistant-action", response_model=ApiResponse[dict])
def resource_editor_action(
    resource_id: UUID,
    payload: EditorActionRequest,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """In-editor AI helper: summarize / rewrite / continue / extract tags using the current draft."""
    try:
        result = library_assistant_service.editor_action(
            current_user.id, resource_id, payload.action, payload.content, payload.selection
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return success(result)


# ── Folders / templates / manual creation ─────────────────────────


class FolderRenameRequest(BaseModel):
    old_name: str
    new_name: str


@router.get("/folders", response_model=ApiResponse[dict])
def list_resource_folders(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    return success(resource_library.list_folders(current_user.id))


@router.post("/folders/rename", response_model=ApiResponse[dict])
def rename_resource_folder(
    payload: FolderRenameRequest,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    try:
        return success(resource_library.rename_folder(current_user.id, payload.old_name, payload.new_name))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/folders/{name}", response_model=ApiResponse[dict])
def delete_resource_folder(name: str, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    try:
        return success(resource_library.delete_folder(current_user.id, name))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/templates", response_model=ApiResponse[List[dict]])
def list_resource_templates(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[List[dict]]:
    _ = current_user
    return success(resource_library.list_templates())


@router.get("/workspaces", response_model=ApiResponse[dict])
def list_resource_workspaces(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    return success(resource_library.list_workspaces(current_user.id))


class SkillCreate(BaseModel):
    name: str
    description: str = ""
    content: str = ""
    resource_type: str = "document"


@router.get("/skills", response_model=ApiResponse[List[dict]])
def list_personal_skills(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[List[dict]]:
    from app.services import skill_service

    return success(skill_service.list_skills(current_user.id))


@router.post("/skills", response_model=ApiResponse[dict])
def create_personal_skill(payload: SkillCreate, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    from app.services import skill_service

    try:
        return success(skill_service.create_skill(
            current_user.id, payload.name, payload.description, payload.content, payload.resource_type,
        ))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/skills/{skill_id}", response_model=ApiResponse[dict])
def delete_personal_skill(skill_id: str, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    from app.services import skill_service

    if not skill_service.delete_skill(current_user.id, skill_id):
        raise HTTPException(status_code=404, detail="技能不存在或不可删除")
    return success({"deleted": True})


class ManualResourceCreate(BaseModel):
    title: str
    content: str = ""
    resource_type: str = "document"
    knowledge_point: str = ""
    folder: str = ""
    workspace: str = ""


@router.post("/manual", response_model=ApiResponse[LearningResource])
def create_manual_resource(
    payload: ManualResourceCreate,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[LearningResource]:
    """Create a user-authored resource (e.g. from a note template)."""
    title = payload.title.strip()
    if not title or len(title) > 200:
        raise HTTPException(status_code=400, detail="标题不能为空且不超过 200 字符")
    if len(payload.folder) > 60:
        raise HTTPException(status_code=400, detail="目录名不能超过 60 字符")
    resource = resource_service.create_manual_resource(
        current_user.id, title, payload.content, payload.resource_type,
        payload.knowledge_point, payload.folder, payload.workspace,
    )
    audit_service.log(current_user.id, "resource.manual_create", resource_id=str(resource.resource_id), title=title)
    return success(resource)


def _extract_upload_text(filename: str, raw: bytes) -> tuple[str, str, Optional[str]]:
    """Extract text from an uploaded file. Never falls back to decoding raw binary bytes."""
    try:
        from app.services.file_parser import parse_uploaded_file
        parsed = parse_uploaded_file(filename or "upload.txt", raw) or ""
    except Exception as exc:
        return "", "failed", str(exc)
    parsed = parsed.strip()
    if not parsed:
        return "", "failed", "未能从文件中提取到文本内容"
    return parsed, "ok", None


@router.post("/upload/preview", response_model=ApiResponse[dict])
def preview_upload_resource(
    file: UploadFile = File(...),
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """Parse an upload without saving it, so the user can confirm the extracted text."""
    raw = file.file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件大小不能超过10MB")
    parsed_content, parse_status, parse_error = _extract_upload_text(file.filename or "upload", raw)
    return success({
        "filename": file.filename or "upload",
        "size": len(raw),
        "parse_status": parse_status,
        "parse_error": parse_error,
        "char_count": len(parsed_content),
        "content_preview": parsed_content[:600],
    })


@router.post("/upload", response_model=ApiResponse[dict])
def upload_resource(
    title: str = Form(...),
    resource_type: str = Form("document"),
    workspace: str = Form(""),
    file: UploadFile = File(...),
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    if len(title) > 200:
        raise HTTPException(status_code=400, detail="标题不能超过200字符")
    raw = file.file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="文件大小不能超过10MB")

    parsed_content, parse_status, parse_error = _extract_upload_text(file.filename or "upload", raw)
    if parse_status != "ok":
        raise HTTPException(status_code=400, detail=f"文件解析失败：{parse_error or '无法提取文本内容'}")

    resource = resource_service.create_user_resource(
        user_id=current_user.id,
        title=title,
        content=parsed_content,
        resource_type=resource_type,
        filename=file.filename or "upload",
        extra_metadata={"file_size": len(raw), "parse_status": parse_status, "workspace": workspace.strip()[:60]},
    )

    # Ingest into user's RAG knowledge base
    try:
        from app.services.document_ingestion import ingest_document
        ingest_document(
            user_id=current_user.id,
            title=title,
            content=parsed_content,
            subject=resource_type,
            source="resource_upload",
        )
    except Exception:
        pass  # non-blocking

    audit_service.log(
        current_user.id, "resource.upload",
        resource_id=str(resource.resource_id), title=resource.title,
        filename=file.filename or "upload", char_count=len(parsed_content),
    )
    return success({
        "resource_id": str(resource.resource_id),
        "title": resource.title,
        "char_count": len(parsed_content),
        "parse_status": parse_status,
    })


# ── Personal Resource Library ─────────────────────────────────────


@router.get("/library", response_model=ApiResponse[dict])
def list_library(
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
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    return success(
        resource_library.list_user_resources(
            current_user.id, resource_type, subject, keyword,
            status=status, difficulty=difficulty, tag=tag, source=source, workflow_id=workflow_id,
            folder=folder, favorite=favorite, workspace=workspace, sort=sort,
            page=page, page_size=page_size,
        )
    )


@router.get("/library/trash", response_model=ApiResponse[dict])
def list_library_trash(
    limit: int = 200,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """List soft-deleted resources (recycle bin)."""
    return success(resource_library.list_deleted_resources(current_user.id, limit=max(1, min(500, limit))))


@router.post("/library/{resource_id}/restore", response_model=ApiResponse[dict])
def restore_library_resource(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    restored = resource_library.restore_resource(current_user.id, resource_id)
    if restored is None:
        raise HTTPException(status_code=404, detail="Trashed resource not found")
    audit_service.log(current_user.id, "resource.restore", resource_id=str(resource_id))
    status = restored.status.value if hasattr(restored.status, "value") else restored.status
    return success({"restored": True, "resource_id": str(resource_id), "status": status})


@router.delete("/library/{resource_id}/permanent", response_model=ApiResponse[dict])
def permanent_delete_library_resource(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    deleted = resource_library.permanent_delete_resource(current_user.id, resource_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Trashed resource not found")
    audit_service.log(current_user.id, "resource.purge", resource_id=str(resource_id))
    return success({"deleted": True})


@router.delete("/library/{resource_id}", response_model=ApiResponse[dict])
def delete_from_library(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    deleted = resource_library.delete_resource(current_user.id, resource_id)
    if deleted:
        audit_service.log(current_user.id, "resource.delete", resource_id=str(resource_id))
    return success({"deleted": deleted})


class LibraryResourceUpdate(BaseModel):
    title: Optional[str] = None
    status: Optional[str] = None
    difficulty: Optional[str] = None
    knowledge_point: Optional[str] = None
    tags: Optional[List[str]] = None
    content: Optional[str] = None
    quality_score: Optional[float] = Field(default=None, ge=0, le=1)
    folder: Optional[str] = None
    favorite: Optional[bool] = None
    pinned: Optional[bool] = None
    workspace: Optional[str] = None


@router.patch("/library/{resource_id}", response_model=ApiResponse[LearningResource])
def update_library_resource(
    resource_id: UUID,
    payload: LibraryResourceUpdate,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[LearningResource]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if "status" in updates:
        if updates["status"] not in {s.value for s in ResourceStatus}:
            raise HTTPException(status_code=400, detail="Invalid resource status")
        existing = resource_service.get_resource(resource_id)
        if existing is None or existing.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Resource not found")
        cur_status = existing.status.value if hasattr(existing.status, "value") else str(existing.status)
        if not resource_library.can_transition_status(cur_status, updates["status"]):
            raise HTTPException(status_code=400, detail=f"状态不能从 {cur_status} 变更为 {updates['status']}")
    if "title" in updates and not updates["title"].strip():
        raise HTTPException(status_code=400, detail="Title cannot be empty")
    if "tags" in updates:
        tags = [str(t).strip() for t in updates["tags"] if str(t).strip()]
        if len(tags) > 20 or any(len(t) > 32 for t in tags):
            raise HTTPException(status_code=400, detail="Too many or too long tags")
        updates["tags"] = tags
    if "folder" in updates:
        folder = str(updates["folder"] or "").strip()
        if len(folder) > 60:
            raise HTTPException(status_code=400, detail="目录名不能超过 60 字符")
        updates["folder"] = folder
    if "workspace" in updates:
        ws = str(updates["workspace"] or "").strip()
        if len(ws) > 60:
            raise HTTPException(status_code=400, detail="学习空间名称不能超过 60 字符")
        updates["workspace"] = ws
    content = updates.pop("content", None)
    result = None
    if content is not None:
        if not content.strip():
            raise HTTPException(status_code=400, detail="Content cannot be empty")
        result = resource_library.update_content_as_new_version(current_user.id, resource_id, content)
        if result is None:
            raise HTTPException(status_code=404, detail="Resource not found")
    if updates:
        result = resource_library.update_resource(current_user.id, resource_id, updates)
        if result is None:
            raise HTTPException(status_code=404, detail="Resource not found")
    if result is None:
        raise HTTPException(status_code=400, detail="No fields to update")
    audit_service.log(
        current_user.id, "resource.update",
        resource_id=str(resource_id), fields=sorted(k for k in payload.model_dump() if payload.model_dump().get(k) is not None),
    )
    return success(result)


class BatchLibraryAction(BaseModel):
    resource_ids: List[UUID]
    action: str  # publish | archive | delete | add_tag | move_folder
    tag: Optional[str] = None
    folder: Optional[str] = None


@router.post("/library/batch", response_model=ApiResponse[dict])
def batch_library_action(
    payload: BatchLibraryAction, current_user: UserDTO = Depends(get_current_user)
) -> ApiResponse[dict]:
    if payload.action not in {"publish", "archive", "delete", "add_tag", "move_folder"}:
        raise HTTPException(status_code=400, detail="Invalid action")
    if len(payload.resource_ids) > 200:
        raise HTTPException(status_code=400, detail="Too many resources (max 200)")
    tag = None
    if payload.action == "add_tag":
        tag = (payload.tag or "").strip()
        if not tag:
            raise HTTPException(status_code=400, detail="标签不能为空")
        if len(tag) > 32:
            raise HTTPException(status_code=400, detail="标签不能超过32字符")
    folder = None
    if payload.action == "move_folder":
        if payload.folder is None:
            raise HTTPException(status_code=400, detail="请输入目录名（留空表示移出目录）")
        folder = payload.folder.strip()
        if len(folder) > 60:
            raise HTTPException(status_code=400, detail="目录名不能超过 60 字符")
    result = resource_library.batch_action(current_user.id, payload.resource_ids, payload.action, tag=tag, folder=folder)
    audit_service.log(
        current_user.id, f"resource.batch.{payload.action}",
        requested=result.get("requested"), affected=result.get("affected"), tag=tag, folder=folder,
    )
    return success(result)


class BatchExportRequest(BaseModel):
    resource_ids: List[UUID]


@router.post("/library/export-batch")
def export_library_batch(
    payload: BatchExportRequest, current_user: UserDTO = Depends(get_current_user)
) -> Response:
    if not payload.resource_ids:
        raise HTTPException(status_code=400, detail="No resources selected")
    if len(payload.resource_ids) > 100:
        raise HTTPException(status_code=400, detail="Too many resources (max 100)")
    data, count = resource_library.build_export_bundle(current_user.id, payload.resource_ids)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": "attachment; filename=resources.zip",
            "X-Exported-Count": str(count),
        },
    )


# ── Question Bank ─────────────────────────────────────────────────


@router.get("/questions/list", response_model=ApiResponse[dict])
def list_questions(
    knowledge_point: Optional[str] = None,
    question_type: Optional[str] = None,
    subject: Optional[str] = None,
    difficulty: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> ApiResponse[dict]:
    return success(resource_library.list_questions(knowledge_point, question_type, subject, difficulty, page, page_size))


@router.get("/questions/export-anki")
def export_questions_anki(current_user: UserDTO = Depends(get_current_user)) -> Response:
    """Export the question bank as an Anki-importable TSV (Front / Back / Tags)."""
    from app.repositories.vertical_loop_repository import repository

    lines = ["#separator:tab", "#html:true", "Front\tBack\tTags"]
    for q in repository.list_questions():
        stem = str(q.get("stem") or "").strip()
        if not stem:
            continue
        options = q.get("options")
        front = stem
        if isinstance(options, list) and options:
            front += "<br>" + "<br>".join(str(o) for o in options)
        answer = q.get("answer")
        answer_text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        back = str(answer_text or "")
        if q.get("explanation"):
            back += f"<br>{q['explanation']}"
        tags = " ".join(str(t).replace(" ", "_") for t in [q.get("subject") or "", q.get("knowledge_point") or ""] if t)
        front = front.replace("\t", " ").replace("\n", "<br>")
        back = back.replace("\t", " ").replace("\n", "<br>")
        lines.append(f"{front}\t{back}\t{tags}")
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=autolearning_question_bank_anki.txt"},
    )


@router.get("/questions/{question_id}", response_model=ApiResponse[dict])
def get_question(question_id: UUID) -> ApiResponse[dict]:
    q = resource_library.get_question(question_id)
    if not q:
        raise HTTPException(status_code=404, detail="Question not found")
    return success(q)


@router.post("/questions", response_model=ApiResponse[dict])
def create_question(payload: QuestionCreate) -> ApiResponse[dict]:
    return success(resource_library.save_question(payload.model_dump()))


@router.delete("/questions/{question_id}", response_model=ApiResponse[dict])
def delete_question(question_id: UUID) -> ApiResponse[dict]:
    return success({"deleted": resource_library.delete_question(question_id)})


class QuestionUpdate(BaseModel):
    stem: Optional[str] = None
    options: Union[dict, Optional[list]] = None
    answer: Union[str, dict, Optional[list]] = None
    explanation: Optional[str] = None
    difficulty_level: Optional[str] = None
    subject: Optional[str] = None
    knowledge_point: Optional[str] = None
    question_type: Optional[str] = None
    tags: Optional[List[str]] = None


@router.patch("/questions/{question_id}", response_model=ApiResponse[dict])
def update_question(question_id: UUID, payload: QuestionUpdate) -> ApiResponse[dict]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")
    if "stem" in updates and not updates["stem"].strip():
        raise HTTPException(status_code=400, detail="Stem cannot be empty")
    updated = resource_library.update_question(question_id, updates)
    if updated is None:
        raise HTTPException(status_code=404, detail="Question not found")
    return success(updated)


class QuestionGenerateRequest(BaseModel):
    knowledge_point: str
    subject: str = "通用"
    overall_level: str = "beginner"


@router.post("/questions/generate", response_model=ApiResponse[dict])
def generate_questions(payload: QuestionGenerateRequest, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    """Auto-generate practice questions for a knowledge point and save to question bank."""
    result = diagnostic_agent.generate_knowledge_point_quiz(
        knowledge_point=payload.knowledge_point,
        subject=payload.subject,
        overall_level=payload.overall_level,
    )
    saved = []
    errors = []
    for i, q in enumerate(result.get("questions", [])):
        try:
            saved_q = resource_library.save_question({
                "knowledge_point": payload.knowledge_point,
                "question_type": "choice",
                "stem": q.get("question", ""),
                "options": q.get("options", []),
                "answer": q.get("answer", ""),
                "explanation": q.get("explanation", ""),
                "difficulty_level": {1: "easy", 2: "medium", 3: "hard"}.get(q.get("difficulty", 1), "medium"),
                "subject": payload.subject,
            })
            saved.append(saved_q)
        except Exception as exc:
            errors.append(f"Q{i}: {exc}")
    return success({"generated": len(result.get("questions", [])), "saved": len(saved), "questions": saved, "errors": errors})


# ── Answer Grading ────────────────────────────────────────────────


class GradeRequest(BaseModel):
    question_id: str  # Accept both UUID and generated IDs like "q-0"
    question_type: str
    stem: str
    standard_answer: Union[str, dict, list]
    user_answer: Union[str, dict, list]
    explanation: Optional[str] = None
    time_spent_seconds: Optional[int] = None
    knowledge_point: Optional[str] = None


@router.post("/grade", response_model=ApiResponse[dict])
def grade_answer(payload: GradeRequest, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    result = grading_service.grade_and_record(
        user_id=current_user.id,
        question_id=payload.question_id,
        question_type=payload.question_type,
        stem=payload.stem,
        standard_answer=payload.standard_answer,
        user_answer=payload.user_answer,
        explanation=payload.explanation,
        time_spent_seconds=payload.time_spent_seconds,
        knowledge_point=payload.knowledge_point,
    )
    return success(result)


@router.get("/answers", response_model=ApiResponse[list])
def get_answer_history(question_id: Optional[UUID] = None, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[list]:
    return success(resource_library.get_user_answer_history(current_user.id, question_id))


@router.get("/wrong-questions", response_model=ApiResponse[list])
def list_wrong_questions(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[list]:
    return success(resource_library.get_wrong_questions(current_user.id))


# ── PPT Generation ─────────────────────────────────────────────────


class PPTGenerateRequest(BaseModel):
    knowledge_point: str
    subject: str = "通用"
    difficulty: str = "medium"


@router.post("/generate-ppt")
def generate_ppt(req: PPTGenerateRequest, current_user: UserDTO = Depends(get_current_user)):
    """Generate a learning presentation for a knowledge point."""
    from fastapi.responses import Response

    from app.services.ppt_service import generate_ppt_from_llm

    try:
        ppt_bytes = generate_ppt_from_llm(
            knowledge_point=req.knowledge_point,
            subject=req.subject,
            difficulty=req.difficulty,
        )
        safe_name = (req.knowledge_point or "presentation").replace("/", "_").replace("\\", "_")[:80]
        filename = f"{safe_name}.pptx"
        return Response(
            content=ppt_bytes,
            media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            headers={
                "Content-Disposition": f"attachment; filename=\"presentation.pptx\"; filename*=UTF-8''{quote(filename)}"
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PPT generation failed: {exc}")


# ── Resource Versions & Export ────────────────────────────────────


@router.get("/{resource_id}/versions", response_model=ApiResponse[dict])
def list_resource_versions(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    resource = resource_service.get_resource(resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    if resource.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your resource")
    versions = resource_library.list_resource_versions(resource_id)
    return success({
        "resource_id": str(resource_id),
        "title": resource.title,
        "current_version": versions[0]["version_no"] if versions else 1,
        "versions": versions,
    })


@router.get("/{resource_id}/versions/diff", response_model=ApiResponse[dict])
def diff_resource_versions(
    resource_id: UUID,
    from_version: int,
    to_version: int,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    resource = resource_service.get_resource(resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    if resource.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your resource")
    result = resource_library.diff_resource_versions(resource_id, from_version, to_version)
    if result is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return success(result)


@router.post("/{resource_id}/versions/{version_no}/restore", response_model=ApiResponse[LearningResource])
def restore_resource_version(
    resource_id: UUID,
    version_no: int,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[LearningResource]:
    """Roll content back to a previous version (stored as a new version)."""
    restored = resource_library.restore_version(current_user.id, resource_id, version_no)
    if restored is None:
        raise HTTPException(status_code=404, detail="Resource or version not found")
    audit_service.log(
        current_user.id, "resource.version_restore",
        resource_id=str(resource_id), version_no=version_no,
    )
    return success(restored)


@router.post("/{resource_id}/regenerate", response_model=ApiResponse[LearningResource])
def regenerate_resource(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[LearningResource]:
    updated = resource_library.regenerate_resource(current_user.id, resource_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    resource_library.record_usage(current_user.id, resource_id, "regenerated")
    return success(updated)


class DeriveResourcesRequest(BaseModel):
    resource_types: List[str] = Field(default_factory=lambda: ["quiz"])
    difficulty: Optional[str] = None


@router.post("/{resource_id}/derive", response_model=ApiResponse[List[LearningResource]])
def derive_resources(
    resource_id: UUID,
    payload: DeriveResourcesRequest,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[List[LearningResource]]:
    """Generate derived resources (quiz/mindmap/document...) using this resource's content as context."""
    if not payload.resource_types or len(payload.resource_types) > 4:
        raise HTTPException(status_code=400, detail="请选择 1-4 种派生类型")
    valid = {t.value for t in ResourceType}
    bad = [t for t in payload.resource_types if t not in valid]
    if bad:
        raise HTTPException(status_code=400, detail=f"不支持的资源类型: {', '.join(bad)}")
    results = resource_service.derive_resources(current_user.id, resource_id, payload.resource_types, payload.difficulty)
    if results is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    audit_service.log(
        current_user.id, "resource.derive",
        source_resource_id=str(resource_id), count=len(results), types=payload.resource_types,
    )
    return success(results)


@router.get("/{resource_id}/usage", response_model=ApiResponse[dict])
def get_resource_usage(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    usage = resource_library.get_resource_usage(current_user.id, resource_id)
    if usage is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return success(usage)


class ShareRequest(BaseModel):
    expires_days: Optional[int] = Field(default=None, ge=1, le=365)


@router.post("/{resource_id}/share", response_model=ApiResponse[dict])
def share_resource(
    resource_id: UUID,
    payload: Optional[ShareRequest] = None,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    result = resource_library.create_share_token(
        current_user.id, resource_id,
        expires_days=(payload.expires_days if payload else None),
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    audit_service.log(
        current_user.id, "resource.share",
        resource_id=str(resource_id), expires_days=(payload.expires_days if payload else None),
    )
    return success({
        "share_token": result["token"],
        "path": f"/share/{result['token']}",
        "expires_at": result.get("expires_at"),
    })


@router.delete("/{resource_id}/share", response_model=ApiResponse[dict])
def unshare_resource(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    if not resource_library.revoke_share_token(current_user.id, resource_id):
        raise HTTPException(status_code=404, detail="Resource not found")
    audit_service.log(current_user.id, "resource.unshare", resource_id=str(resource_id))
    return success({"revoked": True})


@public_router.get("/shared/{token}", response_model=ApiResponse[dict])
def get_shared_resource(token: str) -> ApiResponse[dict]:
    """Public read-only view of a shared resource (no auth)."""
    data = resource_library.get_shared_resource(token)
    if data is None:
        raise HTTPException(status_code=404, detail="Shared resource not found")
    if data.get("expired"):
        raise HTTPException(status_code=410, detail="分享链接已过期")
    return success(data)


@router.get("/{resource_id}/export")
def export_resource(
    resource_id: UUID,
    format: str = "md",
    current_user: UserDTO = Depends(get_current_user),
) -> Response:
    resource = resource_service.get_resource(resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    if resource.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your resource")
    resource_library.record_usage(current_user.id, resource_id, "export")
    safe_title = (resource.title or "resource").replace("/", "_").replace("\\", "_")[:80]
    fmt = (format or "md").lower()
    if fmt == "docx":
        import io as _io

        from docx import Document as DocxDocument

        doc = DocxDocument()
        doc.add_heading(resource.title or "学习资源", level=1)
        doc.add_paragraph(
            f"知识点: {resource.knowledge_point} | 类型: {resource.resource_type.value} | 难度: {resource.difficulty}"
        )
        for line in (resource.content or "").splitlines():
            doc.add_paragraph(line)
        buf = _io.BytesIO()
        doc.save(buf)
        return Response(
            content=buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe_title + '.docx')}"},
        )
    if fmt == "json":
        body = json.dumps(resource.model_dump(mode="json"), ensure_ascii=False, indent=2)
        media_type = "application/json; charset=utf-8"
        filename = f"{safe_title}.json"
    elif fmt == "txt":
        body = resource.content or ""
        media_type = "text/plain; charset=utf-8"
        filename = f"{safe_title}.txt"
    else:
        header = (
            f"# {resource.title}\n\n"
            f"- 知识点: {resource.knowledge_point}\n"
            f"- 类型: {resource.resource_type.value}\n"
            f"- 难度: {resource.difficulty}\n"
            f"- 质量分: {resource.quality_score}\n\n---\n\n"
        )
        body = header + (resource.content or "")
        media_type = "text/markdown; charset=utf-8"
        filename = f"{safe_title}.md"
    return Response(
        content=body.encode("utf-8"),
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


# ── Resource by ID (must be last — catch-all path param) ──────────


@router.get("/{resource_id}", response_model=ApiResponse[LearningResource])
def get_resource(resource_id: UUID, current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[LearningResource]:
    resource = resource_service.get_resource(resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    if resource.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your resource")
    resource_library.record_usage(current_user.id, resource_id, "view")
    return success(resource)

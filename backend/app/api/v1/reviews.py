"""FSRS spaced-repetition review endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.deps import get_current_user
from app.core.response import ApiResponse, success
from app.schemas.auth import UserDTO
from app.services import review_service

router = APIRouter()


class ReviewRateRequest(BaseModel):
    knowledge_point: str = Field(min_length=1, max_length=128)
    rating: int = Field(ge=1, le=4)


@router.get("/due", response_model=ApiResponse[dict])
def get_due_reviews(
    limit: int = Query(default=20, ge=1, le=100),
    include_new: bool = Query(default=True),
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """Due review cards plus new cards drawn from the student's weak topics."""
    return success(review_service.get_due_reviews(current_user.id, limit=limit, include_new=include_new))


@router.get("/summary", response_model=ApiResponse[dict])
def get_review_summary(current_user: UserDTO = Depends(get_current_user)) -> ApiResponse[dict]:
    return success(review_service.get_review_summary(current_user.id))


@router.post("/rate", response_model=ApiResponse[dict])
def rate_review(
    payload: ReviewRateRequest,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """Record a review rating: 1=Again, 2=Hard, 3=Good, 4=Easy."""
    try:
        return success(review_service.rate_review(current_user.id, payload.knowledge_point, payload.rating))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class ReviewCardCreate(BaseModel):
    knowledge_point: str = Field(min_length=1, max_length=80)


@router.post("/cards", response_model=ApiResponse[dict])
def ensure_review_card(
    payload: ReviewCardCreate,
    current_user: UserDTO = Depends(get_current_user),
) -> ApiResponse[dict]:
    """Create a due-now review card for a knowledge point (idempotent)."""
    try:
        return success(review_service.ensure_card(current_user.id, payload.knowledge_point))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/export-anki")
def export_anki(current_user: UserDTO = Depends(get_current_user)) -> Response:
    """Export FSRS review cards as an Anki-importable TSV (Front / Back / Tags)."""
    from app.repositories.vertical_loop_repository import repository

    cards = review_service.list_cards(current_user.id)
    questions = repository.list_questions()
    by_kp: dict = {}
    for q in questions:
        kp = q.get("knowledge_point") or ""
        if kp and kp not in by_kp:
            by_kp[kp] = q
    lines = ["#separator:tab", "#html:true", "Front\tBack\tTags"]
    for card in cards:
        kp = card.get("knowledge_point") or ""
        q = by_kp.get(kp)
        if q:
            front = str(q.get("stem") or kp).replace("\t", " ").replace("\n", "<br>")
            answer = str(q.get("answer") or "").replace("\t", " ").replace("\n", "<br>")
            explanation = str(q.get("explanation") or "").replace("\t", " ").replace("\n", "<br>")
            back = answer + (f"<br>{explanation}" if explanation else "")
        else:
            front = kp.replace("\t", " ")
            back = "复习该知识点"
        lines.append(f"{front}\t{back}\t{kp}")
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=autolearning_anki_cards.txt"},
    )

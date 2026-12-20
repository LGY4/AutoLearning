"""FSRS spaced-repetition review endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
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

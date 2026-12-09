from __future__ import annotations

from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class Recommendation(BaseModel):
    recommendation_id: UUID
    user_id: UUID
    resource_id: Optional[UUID] = None
    title: str
    score: float = Field(ge=0.0, le=1.0)
    recommend_reason: dict = Field(default_factory=dict)

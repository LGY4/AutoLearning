from __future__ import annotations

import os
from uuid import uuid4

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from fastapi.testclient import TestClient

from app.main import app
from app.services import spaced_repetition as fsrs

client = TestClient(app)


def _headers() -> dict[str, str]:
    username = f"review_{uuid4().hex[:8]}"
    data = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Review123456"},
    ).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}


def test_fsrs_interval_growth() -> None:
    state = fsrs.CardState()
    again = fsrs.review_card(state, fsrs.RATING_AGAIN)
    good = fsrs.review_card(state, fsrs.RATING_GOOD)
    easy = fsrs.review_card(state, fsrs.RATING_EASY)
    assert again.reps == 1 and good.reps == 1 and easy.reps == 1
    assert easy.stability > good.stability > again.stability
    assert (good.due - good.last_review) > (again.due - again.last_review)


def test_review_due_and_rate_flow() -> None:
    h = _headers()
    due = client.get("/api/v1/reviews/due", headers=h)
    assert due.status_code == 200
    data = due.json()["data"]
    assert "stats" in data and "items" in data
    assert data["items"], "fresh user should get candidates from the question bank"
    first = data["items"][0]
    assert first["is_new"] is True
    kp = first["knowledge_point"]
    new_before = data["stats"]["new_available"]

    rated = client.post("/api/v1/reviews/rate", headers=h, json={"knowledge_point": kp, "rating": 3})
    assert rated.status_code == 200
    rd = rated.json()["data"]
    assert rd["card"]["reps"] == 1
    assert rd["interval_days"] > 0

    summary = client.get("/api/v1/reviews/summary", headers=h).json()["data"]
    assert summary["total_cards"] == 1
    assert summary["stats"]["new_available"] == new_before - 1
    assert summary["upcoming"], "rated card should be scheduled in the future"

    due_after = client.get("/api/v1/reviews/due?include_new=false", headers=h).json()["data"]
    assert all(item["knowledge_point"] != kp for item in due_after["items"])


def test_review_rate_validation() -> None:
    h = _headers()
    assert client.post("/api/v1/reviews/rate", headers=h, json={"knowledge_point": "kp", "rating": 5}).status_code == 422
    assert client.post("/api/v1/reviews/rate", headers=h, json={"knowledge_point": "   ", "rating": 3}).status_code == 400

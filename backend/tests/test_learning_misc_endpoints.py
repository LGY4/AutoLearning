from __future__ import annotations

import os

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _headers() -> dict[str, str]:
    data = client.post("/api/v1/auth/login", json={"username": "student001", "password": "123456"}).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}


def test_learning_welcome() -> None:
    headers = _headers()
    resp = client.get("/api/v1/learning/welcome", headers=headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "greeting" in data
    assert "today_goal" in data


def test_learning_assess() -> None:
    headers = _headers()
    resp = client.get("/api/v1/learning/assess", headers=headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "mastery_score" in data
    assert "is_cold_start" in data

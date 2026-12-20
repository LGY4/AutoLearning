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


def test_wrong_questions_book() -> None:
    headers = _headers()
    q = client.post("/api/v1/resources/questions", json={
        "knowledge_point": "错题本测试点",
        "question_type": "choice",
        "stem": "1+1=?",
        "options": ["A. 1", "B. 2"],
        "answer": "B",
        "explanation": "1+1=2",
        "difficulty_level": "easy",
        "subject": "数学",
        "tags": [],
    }, headers=headers).json()["data"]
    qid = q["id"]

    g = client.post("/api/v1/resources/grade", headers=headers, json={
        "question_id": qid,
        "question_type": "choice",
        "stem": "1+1=?",
        "standard_answer": "B",
        "user_answer": "A",
        "knowledge_point": "错题本测试点",
    })
    assert g.status_code == 200
    assert g.json()["data"]["is_correct"] is False

    resp = client.get("/api/v1/resources/wrong-questions", headers=headers)
    assert resp.status_code == 200
    items = resp.json()["data"]
    match = [x for x in items if x["question_id"] == qid]
    assert match
    assert match[0]["wrong_count"] >= 1
    assert match[0]["answer"] == "B"

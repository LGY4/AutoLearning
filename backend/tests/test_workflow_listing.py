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


def test_list_workflows_contains_generated() -> None:
    headers = _headers()
    uid = client.get("/api/v1/auth/me", headers=headers).json()["data"]["id"]
    data = client.post(
        "/api/v1/resources/generate",
        json={
            "user_id": uid,
            "subject": "数据结构",
            "knowledge_point": "工作流列表测试点",
            "resource_types": ["reading"],
            "difficulty": "medium",
        },
        headers=headers,
    ).json()["data"]
    wf_id = data["workflow_id"]

    resp = client.get("/api/v1/agent-workflows", headers=headers)
    assert resp.status_code == 200
    items = resp.json()["data"]
    assert isinstance(items, list)
    match = [x for x in items if x["workflow_id"] == wf_id]
    assert match
    assert "status" in match[0]
    assert "task_count" in match[0]

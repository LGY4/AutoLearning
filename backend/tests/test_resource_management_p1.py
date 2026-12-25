from __future__ import annotations

import os
from uuid import uuid4

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _register() -> tuple[dict[str, str], str]:
    username = f"p1_{uuid4().hex[:8]}"
    data = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "P1Manage123456"},
    ).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


def _generate(h: dict[str, str], uid: str, kp: str = "管理测试点") -> dict:
    resp = client.post(
        "/api/v1/resources/generate",
        headers=h,
        json={
            "user_id": uid, "subject": "数据结构", "knowledge_point": kp,
            "resource_types": ["document"], "difficulty": "medium",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_status_transitions() -> None:
    h, uid = _register()
    rid = _generate(h, uid)["resources"][0]["resource_id"]

    for target in ("draft", "reviewing", "published", "archived", "published"):
        resp = client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"status": target})
        assert resp.status_code == 200, (target, resp.text)
        assert resp.json()["data"]["status"] == target

    forbidden = client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"status": "failed"})
    assert forbidden.status_code == 400
    assert "状态不能从" in forbidden.json()["detail"]


def test_batch_add_tag_and_quality_score() -> None:
    h, uid = _register()
    gen = _generate(h, uid, "批量标签测试点")
    rid = gen["resources"][0]["resource_id"]

    batch = client.post(
        "/api/v1/resources/library/batch",
        headers=h,
        json={"resource_ids": [rid], "action": "add_tag", "tag": "重点"},
    )
    assert batch.status_code == 200
    assert batch.json()["data"]["affected"] == 1
    lib = client.get("/api/v1/resources/library", params={"tag": "重点"}, headers=h).json()["data"]
    assert lib["total"] == 1 and "重点" in lib["resources"][0]["tags"]

    empty = client.post(
        "/api/v1/resources/library/batch",
        headers=h,
        json={"resource_ids": [rid], "action": "add_tag", "tag": "  "},
    )
    assert empty.status_code == 400
    too_long = client.post(
        "/api/v1/resources/library/batch",
        headers=h,
        json={"resource_ids": [rid], "action": "add_tag", "tag": "x" * 33},
    )
    assert too_long.status_code == 400

    updated = client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"quality_score": 0.42})
    assert updated.status_code == 200
    assert abs(updated.json()["data"]["quality_score"] - 0.42) < 1e-6
    item = client.get("/api/v1/resources/library", headers=h).json()["data"]["resources"][0]
    assert abs(item["quality_score"] - 0.42) < 1e-6

    assert client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"quality_score": 1.5}).status_code == 422
    assert client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"quality_score": -0.1}).status_code == 422


def test_workflow_batch_grouping() -> None:
    h, uid = _register()
    gen = _generate(h, uid, "批次归组测试点")
    wf_id = gen["workflow_id"]
    rid = gen["resources"][0]["resource_id"]

    lib = client.get("/api/v1/resources/library", headers=h).json()["data"]
    item = next(i for i in lib["resources"] if i["resource_id"] == rid)
    assert item["workflow_id"] == wf_id

    detail = client.get(f"/api/v1/resources/{rid}", headers=h).json()["data"]
    assert detail["metadata"]["workflow_id"] == wf_id

    same = client.get("/api/v1/resources/library", params={"workflow_id": wf_id}, headers=h).json()["data"]
    assert same["total"] == 1
    none = client.get("/api/v1/resources/library", params={"workflow_id": "no-such-batch"}, headers=h).json()["data"]
    assert none["total"] == 0

from __future__ import annotations

import io
import os
import zipfile

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _headers() -> dict[str, str]:
    data = client.post("/api/v1/auth/login", json={"username": "student001", "password": "123456"}).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}


def _user_id(headers: dict[str, str]) -> str:
    return client.get("/api/v1/auth/me", headers=headers).json()["data"]["id"]


def _generate(headers: dict[str, str], uid: str, kp: str, types: list[str]) -> list[dict]:
    data = client.post(
        "/api/v1/resources/generate",
        json={
            "user_id": uid,
            "subject": "数据结构",
            "knowledge_point": kp,
            "resource_types": types,
            "difficulty": "medium",
        },
        headers=headers,
    ).json()["data"]
    return data["resources"]


def test_resource_library_filters_stats_and_versions() -> None:
    headers = _headers()
    uid = _user_id(headers)
    created = _generate(headers, uid, "资源管理测试点A", ["quiz", "reading"])
    assert len(created) == 2
    rid = created[0]["resource_id"]

    lib = client.get("/api/v1/resources/library", headers=headers).json()["data"]
    assert lib["total"] >= 2
    assert lib["stats"]["total"] >= 2
    assert "by_type" in lib["stats"] and "by_status" in lib["stats"]

    item = next(x for x in lib["resources"] if x["resource_id"] == rid)
    assert "current_version" in item
    assert "content_preview" in item
    assert item["status"]

    by_type = client.get("/api/v1/resources/library", params={"resource_type": "quiz"}, headers=headers).json()["data"]
    assert all(x["resource_type"] == "quiz" for x in by_type["resources"])

    by_kw = client.get("/api/v1/resources/library", params={"keyword": "资源管理测试点A"}, headers=headers).json()["data"]
    assert by_kw["total"] >= 2

    by_title = client.get("/api/v1/resources/library", params={"sort": "title_asc"}, headers=headers).json()["data"]
    assert len(by_title["resources"]) >= 1

    versions = client.get(f"/api/v1/resources/{rid}/versions", headers=headers).json()["data"]
    assert versions["current_version"] >= 1
    assert len(versions["versions"]) >= 1


def test_resource_library_patch_batch_and_export() -> None:
    headers = _headers()
    uid = _user_id(headers)
    created = _generate(headers, uid, "资源管理测试点B", ["quiz", "reading"])
    ids = [r["resource_id"] for r in created]
    rid = ids[0]

    # export before any deletion
    md = client.get(f"/api/v1/resources/{rid}/export", params={"format": "md"}, headers=headers)
    assert md.status_code == 200
    assert "#" in md.text or len(md.content) > 0
    js = client.get(f"/api/v1/resources/{rid}/export", params={"format": "json"}, headers=headers)
    assert js.status_code == 200

    # tags: PATCH + filter by tag + keyword matches tag
    tagged = client.patch(f"/api/v1/resources/library/{rid}", json={"tags": ["重点", "排序"]}, headers=headers).json()
    assert tagged["code"] == 0
    assert tagged["data"].get("metadata", {}).get("tags") == ["重点", "排序"]
    by_tag = client.get("/api/v1/resources/library", params={"tag": "重点"}, headers=headers).json()["data"]
    assert any(x["resource_id"] == rid for x in by_tag["resources"])
    by_kw = client.get("/api/v1/resources/library", params={"keyword": "排序"}, headers=headers).json()["data"]
    assert any(x["resource_id"] == rid for x in by_kw["resources"])

    # full-text keyword matches content beyond the 120-char preview window
    detail = client.get(f"/api/v1/resources/{rid}", headers=headers).json()["data"]
    content = detail.get("content") or ""
    assert len(content) > 140
    deep = content[130:142]
    by_deep = client.get("/api/v1/resources/library", params={"keyword": deep}, headers=headers).json()["data"]
    assert any(x["resource_id"] == rid for x in by_deep["resources"])

    # PATCH status + invalid status
    patched = client.patch(f"/api/v1/resources/library/{rid}", json={"status": "archived"}, headers=headers).json()
    assert patched["code"] == 0
    assert patched["data"]["status"] == "archived"
    bad = client.patch(f"/api/v1/resources/library/{rid}", json={"status": "not-a-status"}, headers=headers)
    assert bad.status_code == 400

    archived = client.get("/api/v1/resources/library", params={"status": "archived"}, headers=headers).json()["data"]
    assert any(x["resource_id"] == rid for x in archived["resources"])

    # batch publish / archive / delete
    pub = client.post("/api/v1/resources/library/batch", json={"resource_ids": ids, "action": "publish"}, headers=headers).json()["data"]
    assert pub["affected"] >= 1
    published = client.get("/api/v1/resources/library", params={"status": "published"}, headers=headers).json()["data"]
    assert any(x["resource_id"] == rid for x in published["resources"])

    arch = client.post("/api/v1/resources/library/batch", json={"resource_ids": ids, "action": "archive"}, headers=headers).json()["data"]
    assert arch["affected"] >= 1

    bad_action = client.post("/api/v1/resources/library/batch", json={"resource_ids": ids, "action": "nope"}, headers=headers)
    assert bad_action.status_code == 400

    # batch export zip
    exp = client.post("/api/v1/resources/library/export-batch", json={"resource_ids": ids}, headers=headers)
    assert exp.status_code == 200
    assert exp.headers.get("content-type", "").startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(exp.content)) as zf:
        assert len(zf.namelist()) == len(ids)

    deleted = client.post("/api/v1/resources/library/batch", json={"resource_ids": ids, "action": "delete"}, headers=headers).json()["data"]
    assert deleted["affected"] >= 1
    remaining = client.get("/api/v1/resources/library", headers=headers).json()["data"]
    assert all(x["resource_id"] not in ids for x in remaining["resources"])


def test_workflow_checkpoints_endpoint_disabled_in_memory() -> None:
    headers = _headers()
    uid = _user_id(headers)
    data = client.post(
        "/api/v1/resources/generate",
        json={"user_id": uid, "subject": "数据结构", "knowledge_point": "checkpoint测试点", "resource_types": ["reading"], "difficulty": "medium"},
        headers=headers,
    ).json()["data"]
    wf_id = data["workflow_id"]
    resp = client.get(f"/api/v1/agent-workflows/{wf_id}/checkpoints", headers=headers)
    assert resp.status_code == 200
    payload = resp.json()["data"]
    assert payload["enabled"] is False
    assert payload["count"] == 0
    assert payload["checkpoints"] == []
    missing = client.get("/api/v1/agent-workflows/00000000-0000-0000-0000-000000000000/checkpoints", headers=headers)
    assert missing.status_code == 404


def test_resource_version_diff() -> None:
    headers = _headers()
    uid = _user_id(headers)
    created = _generate(headers, uid, "版本对比测试点", ["quiz"])
    rid = created[0]["resource_id"]

    rg = client.post(f"/api/v1/resources/{rid}/regenerate", headers=headers, json={})
    assert rg.status_code == 200
    vers = client.get(f"/api/v1/resources/{rid}/versions", headers=headers).json()["data"]
    assert any(x["version_no"] == 2 for x in vers["versions"])

    diff = client.get(
        f"/api/v1/resources/{rid}/versions/diff",
        params={"from_version": 1, "to_version": 2},
        headers=headers,
    )
    assert diff.status_code == 200
    data = diff.json()["data"]
    assert "diff" in data
    assert data["from_version"] == 1 and data["to_version"] == 2

    missing = client.get(
        f"/api/v1/resources/{rid}/versions/diff",
        params={"from_version": 1, "to_version": 99},
        headers=headers,
    )
    assert missing.status_code == 404

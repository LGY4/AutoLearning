from __future__ import annotations

import os
from uuid import uuid4

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from fastapi.testclient import TestClient

from app.main import app
from app.schemas.resource import AsyncResourceGenerateResponse

client = TestClient(app)


def _register() -> tuple[dict[str, str], str]:
    username = f"srcm_{uuid4().hex[:8]}"
    data = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Source123456"},
    ).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


def _upload_txt(h: dict[str, str], title: str = "导入讲义") -> dict:
    content = "快速排序采用分治思想。先选基准，再分区，最后递归处理左右两部分。"
    resp = client.post(
        "/api/v1/resources/upload",
        headers=h,
        data={"title": title, "resource_type": "document"},
        files={"file": ("sort_note.txt", content.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_upload_preview_and_parsed_content() -> None:
    h, _ = _register()

    preview = client.post(
        "/api/v1/resources/upload/preview",
        headers=h,
        files={"file": ("note.md", "# 栈\n栈是后进先出的数据结构。".encode("utf-8"), "text/markdown")},
    )
    assert preview.status_code == 200
    pd = preview.json()["data"]
    assert pd["parse_status"] == "ok"
    assert "后进先出" in pd["content_preview"]
    assert pd["char_count"] > 5

    bad = client.post(
        "/api/v1/resources/upload",
        headers=h,
        data={"title": "坏文件", "resource_type": "document"},
        files={"file": ("blob.bin", b"\xff\xfe\x00\x01\x02\x03\xff\xfe", "application/octet-stream")},
    )
    assert bad.status_code == 400, bad.text

    created = _upload_txt(h)
    assert created["parse_status"] == "ok"
    assert created["char_count"] > 10

    detail = client.get(f"/api/v1/resources/{created['resource_id']}", headers=h).json()["data"]
    assert "分治" in detail["content"]
    assert detail["metadata"]["source_type"] == "upload"
    assert detail["metadata"]["filename"] == "sort_note.txt"


def test_source_fields_filter_and_stats() -> None:
    h, uid = _register()
    _upload_txt(h)

    gen = client.post(
        "/api/v1/resources/generate",
        headers=h,
        json={
            "user_id": uid, "subject": "数据结构", "knowledge_point": "来源筛选测试点",
            "resource_types": ["document"], "difficulty": "medium",
        },
    )
    assert gen.status_code == 200, gen.text

    lib = client.get("/api/v1/resources/library", headers=h).json()["data"]
    sources = {item["source_type"] for item in lib["resources"]}
    assert {"upload", "generated"} <= sources
    assert lib["stats"]["by_source"]["upload"] >= 1
    assert lib["stats"]["by_source"]["generated"] >= 1
    upload_item = next(i for i in lib["resources"] if i["source_type"] == "upload")
    assert upload_item["source_origin"] == "sort_note.txt"
    assert upload_item["generated_by"] == "user_upload"

    only_upload = client.get("/api/v1/resources/library", params={"source": "upload"}, headers=h).json()["data"]
    assert only_upload["total"] == 1
    assert only_upload["resources"][0]["source_type"] == "upload"


def test_trash_restore_and_permanent_delete() -> None:
    h, _ = _register()
    created = _upload_txt(h, title="待删除资源")
    rid = created["resource_id"]

    assert client.delete(f"/api/v1/resources/library/{rid}", headers=h).json()["data"]["deleted"] is True
    lib = client.get("/api/v1/resources/library", headers=h).json()["data"]
    assert all(i["resource_id"] != rid for i in lib["resources"])
    assert client.get(f"/api/v1/resources/{rid}", headers=h).status_code == 404

    trash = client.get("/api/v1/resources/library/trash", headers=h).json()["data"]
    assert trash["total"] == 1
    assert trash["resources"][0]["resource_id"] == rid
    assert trash["resources"][0]["deleted_at"]

    # Other users cannot restore or purge someone else's trashed resource
    other_h, _ = _register()
    assert client.post(f"/api/v1/resources/library/{rid}/restore", headers=other_h).status_code == 404

    restored = client.post(f"/api/v1/resources/library/{rid}/restore", headers=h)
    assert restored.status_code == 200
    assert restored.json()["data"]["restored"] is True
    assert client.get(f"/api/v1/resources/{rid}", headers=h).status_code == 200
    assert client.get("/api/v1/resources/library/trash", headers=h).json()["data"]["total"] == 0

    assert client.delete(f"/api/v1/resources/library/{rid}", headers=h).json()["data"]["deleted"] is True
    perm = client.delete(f"/api/v1/resources/library/{rid}/permanent", headers=h)
    assert perm.status_code == 200
    assert client.get("/api/v1/resources/library/trash", headers=h).json()["data"]["total"] == 0
    assert client.get(f"/api/v1/resources/{rid}", headers=h).status_code == 404


def test_workflow_list_has_rerun_params_and_rerun(monkeypatch) -> None:
    h, uid = _register()
    gen = client.post(
        "/api/v1/resources/generate",
        headers=h,
        json={
            "user_id": uid, "subject": "数据结构", "knowledge_point": "工作流重试点",
            "resource_types": ["document"], "difficulty": "hard",
        },
    )
    assert gen.status_code == 200, gen.text
    workflow_id = gen.json()["data"]["workflow_id"]

    listed = client.get("/api/v1/agent-workflows", headers=h).json()["data"]
    item = next(w for w in listed if w["workflow_id"] == workflow_id)
    assert item["knowledge_point"] == "工作流重试点"
    assert item["difficulty"] == "hard"
    assert "error" in item

    calls = {}

    def fake_enqueue(request):
        calls["request"] = request
        return AsyncResourceGenerateResponse(celery_task_id="test-task-1", status="queued", message="queued")

    monkeypatch.setattr("app.services.resource_service.enqueue_resource_generation", fake_enqueue)
    rerun = client.post(f"/api/v1/agent-workflows/{workflow_id}/rerun", headers=h)
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["data"]["celery_task_id"] == "test-task-1"
    assert calls["request"].knowledge_point == "工作流重试点"
    assert calls["request"].difficulty == "hard"
    assert [rt.value for rt in calls["request"].resource_types] == ["document"]

    override = client.post(f"/api/v1/agent-workflows/{workflow_id}/rerun", headers=h, json={"difficulty": "beginner"})
    assert override.status_code == 200
    assert calls["request"].difficulty == "beginner"

    other_h, _ = _register()
    assert client.post(f"/api/v1/agent-workflows/{workflow_id}/rerun", headers=other_h).status_code == 403

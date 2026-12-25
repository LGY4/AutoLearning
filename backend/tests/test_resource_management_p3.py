from __future__ import annotations

import os
from uuid import UUID, uuid4

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _register() -> tuple[dict[str, str], str]:
    username = f"p3_{uuid4().hex[:8]}"
    data = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "P3Manage123456"},
    ).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


def _upload(h: dict[str, str], title: str, content: str) -> str:
    resp = client.post(
        "/api/v1/resources/upload",
        headers=h,
        data={"title": title, "resource_type": "document"},
        files={"file": (f"{title}.txt", content.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["resource_id"]


def test_folders_move_rename_and_delete() -> None:
    h, _ = _register()
    a = _upload(h, "资源A", "内容A。")
    b = _upload(h, "资源B", "内容B。")

    for rid in (a, b):
        assert client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"folder": "数据结构"}).status_code == 200

    folders = client.get("/api/v1/resources/folders", headers=h).json()["data"]
    assert folders["folders"] == [{"name": "数据结构", "count": 2}]
    assert folders["ungrouped"] == 0

    in_folder = client.get("/api/v1/resources/library", params={"folder": "数据结构"}, headers=h).json()["data"]
    assert in_folder["total"] == 2
    ungrouped = client.get("/api/v1/resources/library", params={"folder": "__none__"}, headers=h).json()["data"]
    assert ungrouped["total"] == 0

    renamed = client.post("/api/v1/resources/folders/rename", headers=h, json={"old_name": "数据结构", "new_name": "算法"}).json()["data"]
    assert renamed["renamed"] == 2
    names = [f["name"] for f in client.get("/api/v1/resources/folders", headers=h).json()["data"]["folders"]]
    assert names == ["算法"]

    moved = client.post(
        "/api/v1/resources/library/batch",
        headers=h,
        json={"resource_ids": [a], "action": "move_folder", "folder": ""},
    ).json()["data"]
    assert moved["affected"] == 1
    assert client.get("/api/v1/resources/folders", headers=h).json()["data"]["ungrouped"] == 1

    deleted = client.delete("/api/v1/resources/folders/算法", headers=h).json()["data"]
    assert deleted["ungrouped"] == 1
    folders_after = client.get("/api/v1/resources/folders", headers=h).json()["data"]
    assert folders_after["folders"] == [] and folders_after["ungrouped"] == 2

    assert client.patch(f"/api/v1/resources/library/{a}", headers=h, json={"folder": "x" * 61}).status_code == 400
    assert client.post("/api/v1/resources/library/batch", headers=h, json={"resource_ids": [a], "action": "move_folder"}).status_code == 400


def test_favorite_pin_sort_filter() -> None:
    h, _ = _register()
    a = _upload(h, "收藏资源", "内容。")
    b = _upload(h, "普通资源", "内容。")

    assert client.patch(f"/api/v1/resources/library/{a}", headers=h, json={"favorite": True, "pinned": True}).status_code == 200
    assert client.patch(f"/api/v1/resources/library/{b}", headers=h, json={"favorite": False, "pinned": False}).status_code == 200

    lib = client.get("/api/v1/resources/library", headers=h).json()["data"]
    assert lib["stats"]["favorites"] == 1
    item_a = next(i for i in lib["resources"] if i["resource_id"] == a)
    assert item_a["favorite"] is True and item_a["pinned"] is True

    fav = client.get("/api/v1/resources/library", params={"favorite": "true"}, headers=h).json()["data"]
    assert fav["total"] == 1 and fav["resources"][0]["resource_id"] == a

    pinned = client.get("/api/v1/resources/library", params={"sort": "pinned_desc"}, headers=h).json()["data"]
    assert pinned["resources"][0]["resource_id"] == a


def test_templates_manual_create_and_version_rollback() -> None:
    h, _ = _register()
    templates = client.get("/api/v1/resources/templates", headers=h).json()["data"]
    assert len(templates) >= 4
    assert {"study_note", "mistake_review", "reading_note", "project_log"} <= {t["id"] for t in templates}

    manual = client.post(
        "/api/v1/resources/manual",
        headers=h,
        json={
            "title": "我的学习笔记",
            "content": templates[0]["content"],
            "resource_type": "document",
            "folder": "笔记",
        },
    )
    assert manual.status_code == 200, manual.text
    created = manual.json()["data"]
    assert created["metadata"]["source_type"] == "manual"
    in_folder = client.get("/api/v1/resources/library", params={"folder": "笔记"}, headers=h).json()["data"]
    assert in_folder["total"] == 1

    assert client.post("/api/v1/resources/manual", headers=h, json={"title": "  "}).status_code == 400

    # Version rollback
    up = _upload(h, "版控资源", "版本一内容")
    assert client.patch(f"/api/v1/resources/library/{up}", headers=h, json={"content": "版本二内容"}).status_code == 200
    vers = client.get(f"/api/v1/resources/{up}/versions", headers=h).json()["data"]["versions"]
    assert [v["version_no"] for v in vers][:2] == [2, 1]
    restored = client.post(f"/api/v1/resources/{up}/versions/1/restore", headers=h)
    assert restored.status_code == 200, restored.text
    assert restored.json()["data"]["content"] == "版本一内容"
    vers_after = client.get(f"/api/v1/resources/{up}/versions", headers=h).json()["data"]["versions"]
    assert vers_after[0]["version_no"] == 3
    assert client.post(f"/api/v1/resources/{up}/versions/99/restore", headers=h).status_code == 404


def test_cross_user_resource_access_blocked() -> None:
    h1, _ = _register()
    rid = _upload(h1, "私有资源", "仅本人可见的内容。")
    h2, _ = _register()

    detail = client.get(f"/api/v1/resources/{rid}", headers=h2)
    assert detail.status_code == 403

    batch = client.post("/api/v1/resources/batch", headers=h2, json={"resource_ids": [rid]})
    assert batch.status_code == 200
    assert batch.json()["data"] == []

    export = client.get(f"/api/v1/resources/{rid}/export", headers=h2)
    assert export.status_code == 403


def test_share_expiry_and_view_stats() -> None:
    from app.repositories.vertical_loop_repository import repository

    h, uid = _register()
    rid = _upload(h, "分享有效期测试", "分享内容。")

    bad = client.post(f"/api/v1/resources/{rid}/share", headers=h, json={"expires_days": 0})
    assert bad.status_code == 422

    shared = client.post(f"/api/v1/resources/{rid}/share", headers=h, json={"expires_days": 7})
    assert shared.status_code == 200
    data = shared.json()["data"]
    assert data["expires_at"]
    token = data["share_token"]

    pub = client.get(f"/api/v1/resources/shared/{token}")
    assert pub.status_code == 200
    assert pub.json()["data"]["share_views"] == 1

    usage = client.get(f"/api/v1/resources/{rid}/usage", headers=h).json()["data"]
    assert usage["usage"]["share_view"] == 1

    repository.update_resource(UUID(uid), UUID(rid), {"metadata_patch": {"share_expires_at": "2000-01-01T00:00:00+00:00"}})
    expired = client.get(f"/api/v1/resources/shared/{token}")
    assert expired.status_code == 410

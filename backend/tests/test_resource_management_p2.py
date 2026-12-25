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
    username = f"p2_{uuid4().hex[:8]}"
    data = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "P2Manage123456"},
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


def test_usage_tracking_and_share_link() -> None:
    h, _ = _register()
    rid = _upload(h, "分享与统计测试", "快速排序采用分治思想。先选基准，再分区。")

    assert client.get(f"/api/v1/resources/{rid}", headers=h).status_code == 200
    assert client.get(f"/api/v1/resources/{rid}", headers=h).status_code == 200
    exp = client.get(f"/api/v1/resources/{rid}/export", params={"format": "md"}, headers=h)
    assert exp.status_code == 200

    usage = client.get(f"/api/v1/resources/{rid}/usage", headers=h).json()["data"]
    assert usage["usage"]["view"] == 2
    assert usage["usage"]["export"] == 1
    assert usage["learning_records"]["count"] >= 0

    shared = client.post(f"/api/v1/resources/{rid}/share", headers=h)
    assert shared.status_code == 200
    token = shared.json()["data"]["share_token"]
    public = client.get(f"/api/v1/resources/shared/{token}")
    assert public.status_code == 200
    assert public.json()["data"]["title"] == "分享与统计测试"
    assert "分治" in public.json()["data"]["content"]

    # another user cannot revoke
    other_h, _ = _register()
    assert client.delete(f"/api/v1/resources/{rid}/share", headers=other_h).status_code == 404
    assert client.delete(f"/api/v1/resources/{rid}/share", headers=h).status_code == 200
    assert client.get(f"/api/v1/resources/shared/{token}").status_code == 404


def test_derive_from_resource_and_audit_logs() -> None:
    h, _ = _register()
    rid = _upload(h, "派生源资源", "二叉树的中序遍历遵循左根右的顺序。")

    derived = client.post(
        f"/api/v1/resources/{rid}/derive",
        headers=h,
        json={"resource_types": ["document", "mindmap"], "difficulty": "medium"},
    )
    assert derived.status_code == 200, derived.text
    items = derived.json()["data"]
    assert len(items) == 2
    assert all(item["metadata"]["derived_from"] == rid for item in items)

    lib = client.get("/api/v1/resources/library", headers=h).json()["data"]
    assert lib["total"] == 3
    usage = client.get(f"/api/v1/resources/{rid}/usage", headers=h).json()["data"]
    assert usage["usage"]["derived"] == 1

    bad = client.post(f"/api/v1/resources/{rid}/derive", headers=h, json={"resource_types": ["nope"]})
    assert bad.status_code == 400

    logs = client.get("/api/v1/system/audit-logs", headers=h).json()["data"]
    actions = [log["action"] for log in logs]
    assert "resource.upload" in actions
    assert "resource.derive" in actions


def test_assistant_proposals_with_confirmation() -> None:
    h, _ = _register()
    rid = _upload(h, "草稿待归档", "草稿内容。")
    assert client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"status": "draft"}).status_code == 200

    resp = client.post("/api/v1/resources/assistant", headers=h, json={"message": "帮我归档草稿", "resource_ids": []})
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["action"] == "propose"
    assert data["proposal"]["action"] == "archive"
    assert rid in data["proposal"]["resource_ids"]

    confirm = client.post(
        "/api/v1/resources/assistant/confirm",
        headers=h,
        json={"action": "archive", "resource_ids": data["proposal"]["resource_ids"]},
    )
    assert confirm.status_code == 200
    assert confirm.json()["data"]["affected"] == 1
    archived = client.get("/api/v1/resources/library", params={"status": "archived"}, headers=h).json()["data"]
    assert any(i["resource_id"] == rid for i in archived["resources"])

    rid2 = _upload(h, "低质量资源", "内容较少。")
    assert client.patch(f"/api/v1/resources/library/{rid2}", headers=h, json={"quality_score": 0.3}).status_code == 200
    tag_prop = client.post(
        "/api/v1/resources/assistant",
        headers=h,
        json={"message": "给低于 50% 的资源打标签「待复查」", "resource_ids": []},
    ).json()["data"]
    assert tag_prop["action"] == "propose"
    assert tag_prop["proposal"]["action"] == "add_tag"
    assert tag_prop["proposal"]["tag"] == "待复查"
    confirm_tag = client.post(
        "/api/v1/resources/assistant/confirm",
        headers=h,
        json={
            "action": "add_tag",
            "resource_ids": tag_prop["proposal"]["resource_ids"],
            "tag": "待复查",
        },
    )
    assert confirm_tag.status_code == 200
    tagged = client.get("/api/v1/resources/library", params={"tag": "待复查"}, headers=h).json()["data"]
    assert any(i["resource_id"] == rid2 for i in tagged["resources"])

    bad = client.post(
        "/api/v1/resources/assistant/confirm",
        headers=h,
        json={"action": "delete", "resource_ids": [rid]},
    )
    assert bad.status_code == 400


def test_semantic_search_alerts_and_unified_sources(monkeypatch, tmp_path) -> None:
    from app.core.config import get_settings
    from app.services import embedding_service, library_assistant_service

    monkeypatch.setattr(get_settings(), "chroma_persist_dir", str(tmp_path))
    h, uid = _register()
    _upload(h, "快速排序详解", "快速排序采用分治思想。先选基准，再分区，最后递归。")

    library_assistant_service._EMBED_CACHE.pop(str(uid), None)
    monkeypatch.setattr(library_assistant_service, "_is_mock", lambda: False)

    def fake_embed(text: str):
        return [1.0, 0.0, 0.0] if ("排序" in text or "整理数据" in text) else [0.0, 1.0, 0.0]

    monkeypatch.setattr(embedding_service, "embed_text", fake_embed)
    hits = library_assistant_service.search_resources(UUID(uid), "整理数据", limit=5, semantic=True)
    assert any("快速排序" in (hit.get("title") or "") for hit in hits)

    alerts = client.get("/api/v1/system/alerts", headers=h)
    assert alerts.status_code == 200
    assert alerts.json()["data"]["status"] in ("healthy", "degraded")
    assert isinstance(alerts.json()["data"]["alerts"], list)

    sources = client.get("/api/v1/knowledge/sources", headers=h)
    assert sources.status_code == 200
    assert "items" in sources.json()["data"]

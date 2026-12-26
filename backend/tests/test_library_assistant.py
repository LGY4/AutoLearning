from __future__ import annotations

import os
from uuid import uuid4

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _register() -> dict[str, str]:
    username = f"asst_{uuid4().hex[:8]}"
    data = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Assist123456"},
    ).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}


def _upload(h: dict[str, str], title: str, content: str) -> str:
    resp = client.post(
        "/api/v1/resources/upload",
        headers=h,
        data={"title": title, "resource_type": "document"},
        files={"file": (f"{title}.txt", content.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["resource_id"]


def _ask(h: dict[str, str], message: str, resource_ids: list[str] | None = None) -> dict:
    resp = client.post(
        "/api/v1/resources/assistant",
        headers=h,
        json={"message": message, "resource_ids": resource_ids or []},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_assistant_search_overview_and_answer() -> None:
    h = _register()
    qs = _upload(h, "快速排序详解", "快速排序采用分治思想。先选基准，再分区，最后递归处理左右两部分。")
    _upload(h, "栈与队列", "栈是后进先出的数据结构。队列是先进先出的数据结构。")

    search = _ask(h, "搜索 排序")
    assert search["action"] == "search"
    assert any(r["resource_id"] == qs for r in search["results"])
    assert "快速排序" in search["reply"]

    ov = _ask(h, "概览我的资源")
    assert ov["action"] == "overview"
    assert ov["overview"]["total"] == 2
    assert "共 2 个资源" in ov["reply"]

    ans = _ask(h, "快速排序的思想是什么？")
    assert ans["action"] == "answer"
    assert ans["results"]
    assert ans["reply"].strip()


def test_assistant_summarize_and_tags() -> None:
    h = _register()
    rid = _upload(h, "动态规划入门", "动态规划通过把问题拆分成重叠子问题来求解。状态转移方程是关键。")

    summary = _ask(h, "总结选中的资源", [rid])
    assert summary["action"] == "summarize"
    assert summary["results"] and summary["results"][0]["resource_id"] == rid
    assert "动态规划" in summary["reply"]

    tags = _ask(h, "为选中的资源推荐标签", [rid])
    assert tags["action"] == "suggest_tags"
    assert tags["suggestions"] and tags["suggestions"][0]["resource_id"] == rid
    assert tags["suggested_tags"]
    assert any("动态规划" in t for t in tags["suggested_tags"])


def test_assistant_duplicate_detection_and_validation() -> None:
    h = _register()
    _upload(h, "重复标题资源", "重复内容一。")
    _upload(h, "重复标题资源", "重复内容二。")
    ov = _ask(h, "检查重复资源")
    assert ov["action"] == "overview"
    assert ov["overview"]["duplicate_groups"] >= 1

    empty = client.post("/api/v1/resources/assistant", headers=h, json={"message": "   ", "resource_ids": []})
    assert empty.status_code == 400

    # Another user's resource id must not be readable through the assistant
    other = _register()
    leaked = _ask(other, "总结选中的资源", [ov["results"][0]["resource_id"]] if ov["results"] else ["00000000-0000-0000-0000-000000000000"])
    assert leaked["action"] == "summarize"
    assert leaked["results"] == []


def test_assistant_multiturn_history_coreference() -> None:
    h = _register()
    a = _upload(h, "快速排序详解", "快速排序采用分治思想。")
    b = _upload(h, "栈与队列", "栈是后进先出的数据结构。")
    history = [
        {"role": "user", "content": "找一下相关资源"},
        {"role": "assistant", "content": "找到 2 个资源", "resource_ids": [a, b]},
    ]

    first = _ask_with_history(h, "总结第一个", history)
    assert first["action"] == "summarize"
    assert first["results"] and first["results"][0]["resource_id"] == a

    tags = _ask_with_history(h, "为这些资源推荐标签", history)
    assert tags["action"] == "suggest_tags"
    assert len(tags["suggestions"]) == 2

    # Without history the unresolved reference should not leak other data
    no_hist = client.post(
        "/api/v1/resources/assistant",
        headers=h,
        json={"message": "总结第一个", "resource_ids": [], "history": []},
    ).json()["data"]
    assert no_hist["results"] == []


def _ask_with_history(h: dict[str, str], message: str, history: list[dict]) -> dict:
    resp = client.post(
        "/api/v1/resources/assistant",
        headers=h,
        json={"message": message, "resource_ids": [], "history": history},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_editor_ai_actions() -> None:
    h = _register()
    rid = _upload(h, "分行算法笔记", "快速排序采用分治思想。先选基准，再分区，最后递归处理。")
    rid_other = _upload(h, "另一份笔记", "栈是后进先出的数据结构。")

    # summarize uses the explicitly passed draft content
    s = client.post(
        f"/api/v1/resources/{rid}/assistant-action",
        headers=h,
        json={"action": "summarize", "content": "红黑树通过旋转与变色维持平衡。插入后最多两次旋转。"},
    )
    assert s.status_code == 200, s.text
    assert "红黑树" in s.json()["data"]["result"]

    rw = client.post(f"/api/v1/resources/{rid}/assistant-action", headers=h, json={"action": "rewrite", "content": "内容一。  内容二。"})
    assert rw.status_code == 200 and rw.json()["data"]["result"]

    ct = client.post(f"/api/v1/resources/{rid}/assistant-action", headers=h, json={"action": "continue", "content": "动态规划通过状态转移求解。"})
    assert ct.status_code == 200 and ct.json()["data"]["result"]

    tg = client.post(f"/api/v1/resources/{rid}/assistant-action", headers=h, json={"action": "tags", "content": "快速排序采用分治思想，选择基准进行分区。"})
    assert tg.status_code == 200 and tg.json()["data"]["tags"]

    bad = client.post(f"/api/v1/resources/{rid}/assistant-action", headers=h, json={"action": "delete_all"})
    assert bad.status_code == 400

    other = _register()
    forbidden = client.post(f"/api/v1/resources/{rid_other}/assistant-action", headers=other, json={"action": "summarize", "content": "x"})
    assert forbidden.status_code == 404

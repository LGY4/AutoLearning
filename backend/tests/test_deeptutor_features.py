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
    username = f"dt_{uuid4().hex[:8]}"
    data = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Deep123456"},
    ).json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]["id"]


def _upload(h: dict[str, str], title: str = "笔记资源", content: str = "快速排序采用分治思想。先选基准再分区。") -> str:
    resp = client.post(
        "/api/v1/resources/upload", headers=h,
        data={"title": title, "resource_type": "document"},
        files={"file": (f"{title}.txt", content.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["resource_id"]


def test_task_board_calendar_and_ics() -> None:
    h, _ = _register()
    created = client.post("/api/v1/tasks", headers=h, json={
        "title": "复习二叉树", "knowledge_point": "二叉树", "due_date": "2026-12-30",
    })
    assert created.status_code == 200, created.text
    tid = created.json()["data"]["task_id"]

    listed = client.get("/api/v1/tasks", headers=h).json()["data"]
    assert listed["stats"]["todo"] == 1 and listed["tasks"][0]["title"] == "复习二叉树"

    done = client.patch(f"/api/v1/tasks/{tid}", headers=h, json={"status": "done"})
    assert done.status_code == 200 and done.json()["data"]["status"] == "done"

    cal = client.get("/api/v1/tasks/calendar", headers=h).json()["data"]
    assert any(e["type"] == "task" and e["date"] == "2026-12-30" for e in cal["events"])

    ics = client.get("/api/v1/tasks/calendar.ics", headers=h)
    assert ics.status_code == 200
    assert "BEGIN:VCALENDAR" in ics.text and "VEVENT" in ics.text and "复习二叉树" in ics.text

    assert client.delete(f"/api/v1/tasks/{tid}", headers=h).status_code == 200
    assert client.post("/api/v1/tasks", headers=h, json={"title": "  "}).status_code == 400


def test_memory_inspect_and_override() -> None:
    h, uid = _register()
    mem = client.get("/api/v1/memory", headers=h)
    assert mem.status_code == 200
    data = mem.json()["data"]
    assert {"l1", "l2", "l3"} <= set(data)

    patched = client.patch("/api/v1/memory", headers=h, json={
        "knowledge_point": "快速排序", "note": "我总是忘记基准选择", "pinned": True,
    })
    assert patched.status_code == 200
    assert patched.json()["data"]["note"] == "我总是忘记基准选择"

    from app.services import memory_service

    notes = memory_service.get_memory_notes(UUID(uid))
    assert notes.get("快速排序") == "我总是忘记基准选择"

    client.patch("/api/v1/memory", headers=h, json={"knowledge_point": "快速排序", "hidden": True})
    assert "快速排序" not in memory_service.get_memory_notes(UUID(uid))
    assert client.patch("/api/v1/memory", headers=h, json={"knowledge_point": "  "}).status_code in (400, 422)


def test_journal_and_skills() -> None:
    h, _ = _register()
    _upload(h, "日志测试资源")
    journal = client.get("/api/v1/journal", headers=h).json()["data"]
    assert any(item["type"] == "资源" for item in journal)
    md = client.get("/api/v1/journal/export", headers=h)
    assert md.status_code == 200 and "# 学习日志" in md.text

    skills = client.get("/api/v1/resources/skills", headers=h).json()["data"]
    assert any(s.get("builtin") for s in skills) and len(skills) >= 4

    created = client.post("/api/v1/resources/skills", headers=h, json={
        "name": "周测冲刺", "description": "一周复习", "content": "# 周测\n- [ ] 错题回顾",
    })
    assert created.status_code == 200, created.text
    sid = created.json()["data"]["skill_id"]
    assert sid.startswith("user:")
    after = client.get("/api/v1/resources/skills", headers=h).json()["data"]
    assert any(s["id"] == sid for s in after)
    assert client.delete(f"/api/v1/resources/skills/{sid}", headers=h).status_code == 200
    assert client.delete("/api/v1/resources/skills/builtin:study_note", headers=h).status_code == 404


def test_editor_selection_actions_and_anki_exports() -> None:
    h, _ = _register()
    rid = _upload(h, "选择助手测试", "动态规划通过状态转移方程求解重叠子问题。")

    ex = client.post(f"/api/v1/resources/{rid}/assistant-action", headers=h, json={
        "action": "explain", "content": "动态规划通过状态转移方程求解重叠子问题。", "selection": "状态转移方程",
    })
    assert ex.status_code == 200 and ex.json()["data"]["result"]

    mq = client.post(f"/api/v1/resources/{rid}/assistant-action", headers=h, json={
        "action": "make_question", "content": "动态规划通过状态转移方程求解重叠子问题。", "selection": "动态规划",
    })
    assert mq.status_code == 200
    q = mq.json()["data"]["question"]
    assert q["stem"] and q["answer"]

    mf = client.post(f"/api/v1/resources/{rid}/assistant-action", headers=h, json={
        "action": "make_flashcard", "content": "动态规划通过状态转移方程求解重叠子问题。", "selection": "状态转移方程",
    })
    assert mf.status_code == 200
    card = mf.json()["data"]["flashcard"]
    assert card["front"] and card["back"]

    # ensure review card + Anki exports
    ensured = client.post("/api/v1/reviews/cards", headers=h, json={"knowledge_point": "动态规划"})
    assert ensured.status_code == 200 and ensured.json()["data"]["knowledge_point"] == "动态规划"
    anki_cards = client.get("/api/v1/reviews/export-anki", headers=h)
    assert anki_cards.status_code == 200 and "Front\tBack\tTags" in anki_cards.text and "动态规划" in anki_cards.text

    client.post("/api/v1/resources/questions", headers=h, json={
        "knowledge_point": "动态规划", "question_type": "short_answer",
        "stem": "什么是状态转移方程？", "answer": "描述状态之间关系的方程", "explanation": "e",
        "difficulty_level": "medium", "subject": "算法",
    })
    anki_q = client.get("/api/v1/resources/questions/export-anki", headers=h)
    assert anki_q.status_code == 200 and "什么是状态转移方程" in anki_q.text


def test_workspace_settings_readiness_and_eval_metrics() -> None:
    h, _ = _register()
    rid = _upload(h, "空间归属测试")
    assert client.patch(f"/api/v1/resources/library/{rid}", headers=h, json={"workspace": "数据结构"}).status_code == 200
    ws = client.get("/api/v1/resources/workspaces", headers=h).json()["data"]
    assert any(w["name"] == "数据结构" for w in ws["workspaces"])
    filtered = client.get("/api/v1/resources/library", params={"workspace": "数据结构"}, headers=h).json()["data"]
    assert filtered["total"] == 1

    settings = client.get("/api/v1/system/settings", headers=h)
    assert settings.status_code == 200 and "model" in settings.json()["data"]
    readiness = client.get("/api/v1/system/readiness", headers=h)
    assert readiness.status_code == 200
    rd = readiness.json()["data"]
    assert rd["status"] in ("ready", "degraded", "blocked") and rd["checks"]

    assert client.get("/api/v1/knowledge/index/versions", headers=h).status_code == 200

    from app.ops.eval_rag import compute_metrics

    m = compute_metrics(["a", "b", "c"], ["a", "b"])
    assert m["recall@5"] == 1.0
    assert abs(m["precision@5"] - 0.4) < 1e-6
    assert m["map@5"] > 0.7

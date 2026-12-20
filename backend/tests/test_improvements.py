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


def _uid(h: dict[str, str]) -> str:
    return client.get("/api/v1/auth/me", headers=h).json()["data"]["id"]


def test_choice_grading_normalization() -> None:
    h = _headers()
    cases = [("A", "a", True), ("AB", "BA", True), ("B.", " b ", True), ("A", "B", False)]
    for std, usr, expected in cases:
        resp = client.post(
            "/api/v1/resources/grade",
            headers=h,
            json={
                "question_id": "q-norm-test",
                "question_type": "choice",
                "stem": "s",
                "standard_answer": std,
                "user_answer": usr,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["is_correct"] is expected


def test_question_patch_update() -> None:
    h = _headers()
    q = client.post(
        "/api/v1/resources/questions",
        headers=h,
        json={
            "knowledge_point": "kp",
            "question_type": "choice",
            "stem": "old stem",
            "options": ["A.1", "B.2"],
            "answer": "B",
            "explanation": "e",
            "difficulty_level": "easy",
            "subject": "s",
            "tags": [],
        },
    ).json()["data"]
    qid = q["id"]
    up = client.patch(
        f"/api/v1/resources/questions/{qid}",
        headers=h,
        json={"stem": "new stem", "answer": "A", "explanation": "new e"},
    )
    assert up.status_code == 200
    got = client.get(f"/api/v1/resources/questions/{qid}", headers=h).json()["data"]
    assert got["stem"] == "new stem"
    assert got["answer"] == "A"
    assert got["explanation"] == "new e"


def test_content_edit_new_version_tag_stats_docx_export() -> None:
    h = _headers()
    uid = _uid(h)
    created = client.post(
        "/api/v1/resources/generate",
        headers=h,
        json={
            "user_id": uid,
            "subject": "数据结构",
            "knowledge_point": "内容编辑测试点",
            "resource_types": ["document"],
            "difficulty": "medium",
        },
    ).json()["data"]
    rid = created["resources"][0]["resource_id"]

    patched = client.patch(
        f"/api/v1/resources/library/{rid}",
        headers=h,
        json={"content": "我手动编辑后的正文内容 QUICK", "tags": ["手动"]},
    )
    assert patched.status_code == 200
    assert "QUICK" in (patched.json()["data"]["content"] or "")

    vers = client.get(f"/api/v1/resources/{rid}/versions", headers=h).json()["data"]
    assert any(x["version_no"] == 2 for x in vers["versions"])

    lib = client.get("/api/v1/resources/library", headers=h).json()["data"]
    assert "手动" in (lib["stats"].get("by_tag") or {})

    exp = client.get(f"/api/v1/resources/{rid}/export", params={"format": "docx"}, headers=h)
    assert exp.status_code == 200
    assert len(exp.content) > 1000

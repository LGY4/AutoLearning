"""End-to-end API smoke test against a running backend.

Usage (from backend/):
    python scripts/smoke_api.py [--base http://127.0.0.1:8000/api/v1]

Registers a throw-away user (smoke_xxx) and walks through the core resource
management flows. Exit code 0 on success.
"""
from __future__ import annotations

import argparse
import sys
import uuid

import httpx


def _check(cond: bool, label: str) -> None:
    if not cond:
        raise AssertionError(label)
    print(f"  OK  {label}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    c = httpx.Client(timeout=120)

    # 1. register / auth
    username = f"smoke_{uuid.uuid4().hex[:8]}"
    reg = c.post(f"{base}/auth/register", json={"username": username, "password": "Smoke123456"})
    _check(reg.status_code == 200, "register")
    token = reg.json()["data"]["access_token"]
    h = {"Authorization": f"Bearer {token}"}

    # 2. upload + parsed content + source filter
    up = c.post(
        f"{base}/resources/upload", headers=h,
        data={"title": "冒烟测试资源", "resource_type": "document"},
        files={"file": ("smoke.txt", "快速排序采用分治思想，先选基准再分区。".encode("utf-8"), "text/plain")},
    )
    _check(up.status_code == 200 and up.json()["data"]["parse_status"] == "ok", "upload parsed text")
    rid = up.json()["data"]["resource_id"]
    detail = c.get(f"{base}/resources/{rid}", headers=h)
    _check(detail.status_code == 200 and "分治" in detail.json()["data"]["content"], "detail content")
    lib = c.get(f"{base}/resources/library", params={"source": "upload"}, headers=h).json()["data"]
    _check(lib["total"] == 1 and lib["resources"][0]["source_origin"] == "smoke.txt", "source filter & origin")

    # 3. folder / favorite / pinned
    patch = c.patch(f"{base}/resources/library/{rid}", headers=h, json={"folder": "冒烟目录", "favorite": True, "pinned": True})
    _check(patch.status_code == 200, "patch folder/favorite/pinned")
    folders = c.get(f"{base}/resources/folders", headers=h).json()["data"]
    _check(folders["folders"] == [{"name": "冒烟目录", "count": 1}], "folder listing")

    # 4. templates + manual create
    tpl = c.get(f"{base}/resources/templates", headers=h).json()["data"]
    _check(len(tpl) >= 4, "templates")
    manual = c.post(f"{base}/resources/manual", headers=h, json={"title": "冒烟笔记", "content": tpl[0]["content"], "folder": "冒烟目录"})
    _check(manual.status_code == 200 and manual.json()["data"]["metadata"]["source_type"] == "manual", "manual create")
    mid = manual.json()["data"]["resource_id"]

    # 5. version edit + rollback
    _check(c.patch(f"{base}/resources/library/{mid}", headers=h, json={"content": "修改后的内容"}).status_code == 200, "edit content")
    rb = c.post(f"{base}/resources/{mid}/versions/1/restore", headers=h, json={})
    _check(rb.status_code == 200 and rb.json()["data"]["content"] == tpl[0]["content"], "version rollback")

    # 6. assistant
    ask = c.post(f"{base}/resources/assistant", headers=h, json={"message": "概览我的资源", "resource_ids": []})
    _check(ask.status_code == 200 and ask.json()["data"]["action"] == "overview", "assistant overview")
    search = c.post(f"{base}/resources/assistant", headers=h, json={
        "message": "总结第一个", "resource_ids": [],
        "history": [{"role": "assistant", "content": "x", "resource_ids": [rid]}],
    })
    _check(search.status_code == 200 and search.json()["data"]["action"] == "summarize", "assistant multi-turn coreference")
    act = c.post(f"{base}/resources/{mid}/assistant-action", headers=h, json={
        "action": "summarize", "content": "动态规划通过状态转移方程求解重叠子问题。",
    })
    _check(act.status_code == 200 and bool(act.json()["data"].get("result")), "editor AI action")

    # 7. share (expiry + view count) + revoke
    sh = c.post(f"{base}/resources/{rid}/share", headers=h, json={"expires_days": 7})
    _check(sh.status_code == 200 and sh.json()["data"]["expires_at"], "share with expiry")
    token_ = sh.json()["data"]["share_token"]
    pub = c.get(f"{base}/resources/shared/{token_}")
    _check(pub.status_code == 200 and pub.json()["data"]["share_views"] == 1, "public share + view count")
    _check(c.delete(f"{base}/resources/{rid}/share", headers=h).status_code == 200, "revoke share")

    # 8. reviews
    due = c.get(f"{base}/reviews/due", headers=h)
    _check(due.status_code == 200 and "items" in due.json()["data"], "review queue")
    rated = c.post(f"{base}/reviews/rate", headers=h, json={"knowledge_point": "冒烟测试资源", "rating": 3})
    _check(rated.status_code == 200 and rated.json()["data"]["card"]["reps"] == 1, "review rate")

    # 9. system endpoints
    _check(c.get(f"{base}/system/alerts", headers=h).status_code == 200, "system alerts")
    logs = c.get(f"{base}/system/audit-logs", headers=h).json()["data"]
    _check(any(entry["action"] == "resource.upload" for entry in logs), "audit logs")
    _check(c.get(f"{base}/knowledge/sources", headers=h).status_code == 200, "unified sources")

    print(f"\nSmoke test passed. Test user: {username}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(f"\nFAILED: {exc}")
        sys.exit(1)

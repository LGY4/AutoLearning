"""Study task board + calendar (.ics) built on append-only user records."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID, uuid4

from app.repositories.vertical_loop_repository import repository

TASK_STATUSES = {"todo", "doing", "done"}
_EDITABLE = {"title", "note", "status", "due_date", "knowledge_point", "archived", "workspace"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _all_records(user_id: UUID) -> List[dict]:
    return repository.list_user_records(user_id, "task", limit=2000)


def list_tasks(user_id: UUID, include_archived: bool = False) -> List[dict]:
    latest: Dict[str, dict] = {}
    for ev in _all_records(user_id):
        tid = ev.get("task_id")
        if not tid:
            continue
        if ev.get("op") == "delete":
            latest.pop(str(tid), None)
            continue
        prev = latest.get(str(tid), {})
        merged = {**prev, **{k: v for k, v in ev.items() if k not in ("op",) and not k.startswith("_")}}
        merged["task_id"] = tid
        merged["_ts"] = ev.get("_ts", prev.get("_ts", 0))
        latest[str(tid)] = merged
    tasks = list(latest.values())
    if not include_archived:
        tasks = [t for t in tasks if not t.get("archived")]
    tasks.sort(key=lambda t: (t.get("status") == "done", t.get("due_date") or "9999-99-99", -(t.get("_ts") or 0)))
    for t in tasks:
        t.pop("_ts", None)
    return tasks


def create_task(
    user_id: UUID,
    title: str,
    note: str = "",
    knowledge_point: str = "",
    due_date: str = "",
    workspace: str = "",
) -> dict:
    title = (title or "").strip()
    if not title:
        raise ValueError("任务标题不能为空")
    if len(title) > 120:
        raise ValueError("任务标题不能超过 120 字符")
    now = time.time()
    task = {
        "task_id": uuid4().hex[:12],
        "title": title,
        "note": (note or "").strip()[:500],
        "knowledge_point": (knowledge_point or "").strip()[:80],
        "due_date": (due_date or "").strip()[:10],
        "workspace": (workspace or "").strip()[:60],
        "status": "todo",
        "archived": False,
        "created_at": _now_iso(),
    }
    repository.append_user_record(user_id, "task", {"op": "upsert", **task, "_ts": now})
    return task


def update_task(user_id: UUID, task_id: str, updates: dict) -> Optional[dict]:
    tasks = {t["task_id"]: t for t in list_tasks(user_id, include_archived=True)}
    current = tasks.get(str(task_id))
    if current is None:
        return None
    clean = {}
    for key in _EDITABLE:
        if key in updates and updates[key] is not None:
            clean[key] = updates[key]
    if "status" in clean and clean["status"] not in TASK_STATUSES:
        raise ValueError("任务状态不正确")
    if "title" in clean:
        clean["title"] = str(clean["title"]).strip()
        if not clean["title"]:
            raise ValueError("任务标题不能为空")
    merged = {**current, **clean}
    repository.append_user_record(user_id, "task", {"op": "upsert", **merged, "_ts": time.time()})
    return merged


def delete_task(user_id: UUID, task_id: str) -> bool:
    tasks = {t["task_id"] for t in list_tasks(user_id, include_archived=True)}
    if str(task_id) not in tasks:
        return False
    repository.append_user_record(user_id, "task", {"op": "delete", "task_id": str(task_id), "_ts": time.time()})
    return True


def get_calendar(user_id: UUID, month: Optional[str] = None) -> dict:
    """Calendar events: task due dates + FSRS card due dates."""
    events: List[dict] = []
    for t in list_tasks(user_id):
        if t.get("due_date"):
            events.append({
                "date": t["due_date"], "type": "task", "title": t.get("title", "任务"),
                "status": t.get("status"), "task_id": t.get("task_id"),
            })
    try:
        from app.services import review_service

        for card in review_service.list_cards(user_id):
            due = str(card.get("due") or "")[:10]
            if due:
                events.append({"date": due, "type": "review", "title": f"复习：{card.get('knowledge_point', '')}"})
    except Exception:
        pass
    if month:
        events = [e for e in events if str(e.get("date", "")).startswith(month)]
    events.sort(key=lambda e: e.get("date", ""))
    return {"month": month or "", "events": events, "count": len(events)}


def _ics_escape(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def export_ics(user_id: UUID) -> str:
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AutoLearning//Study Calendar//CN", "CALSCALE:GREGORIAN",
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for ev in get_calendar(user_id)["events"]:
        date = str(ev.get("date") or "").replace("-", "")
        if len(date) != 8:
            continue
        uid = uuid4().hex
        summary = ("[任务] " if ev.get("type") == "task" else "[复习] ") + str(ev.get("title") or "")
        lines += [
            "BEGIN:VEVENT", f"UID:{uid}@autolearning", f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{date}", f"DTEND;VALUE=DATE:{date}",
            f"SUMMARY:{_ics_escape(summary)}", "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"

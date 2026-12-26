"""Learning journal timeline built from learning records, answers and resource activity."""
from __future__ import annotations

from typing import List
from uuid import UUID

from app.repositories.vertical_loop_repository import repository

_ACTION_LABELS = {
    "resource.upload": "上传资源",
    "resource.manual_create": "新建资源",
    "resource.update": "编辑资源",
    "resource.delete": "删除资源",
    "resource.restore": "恢复资源",
    "resource.purge": "永久删除资源",
    "resource.derive": "生成关联资源",
    "resource.share": "分享资源",
    "resource.unshare": "取消分享",
    "resource.version_restore": "回滚版本",
}


def get_journal(user_id: UUID, limit: int = 60) -> List[dict]:
    items: List[dict] = []
    for rec in repository.list_learning_records(user_id):
        score = rec.get("score")
        items.append({
            "type": "练习",
            "title": rec.get("knowledge_point") or "学习记录",
            "detail": f"{'得分' if score is not None else '完成'}{f' {score} 分' if score is not None else ''}",
            "at": rec.get("created_at") or "",
        })
    for rec in repository.get_user_answer_history(user_id, limit=40):
        items.append({
            "type": "答题",
            "title": "答对" if rec.get("is_correct") else "答错",
            "detail": f"{rec.get('score', 0)} 分",
            "at": rec.get("submitted_at") or "",
        })
    try:
        from app.services import audit_service

        for log in audit_service.list_logs(user_id, limit=40):
            action = log.get("action") or ""
            detail = log.get("detail") or {}
            label = _ACTION_LABELS.get(action) or ("批量操作" if ".batch." in action else "资源操作")
            summary = []
            if detail.get("title"):
                summary.append(f"《{detail['title']}》")
            if detail.get("affected") is not None:
                summary.append(f"影响 {detail['affected']} 项")
            if detail.get("count") is not None:
                summary.append(f"生成 {detail['count']} 个")
            items.append({
                "type": "资源", "title": label, "detail": " ".join(summary),
                "at": log.get("created_at") or "",
            })
    except Exception:
        pass
    items.sort(key=lambda x: x.get("at") or "", reverse=True)
    return items[:limit]


def export_markdown(user_id: UUID, limit: int = 200) -> str:
    items = get_journal(user_id, limit=limit)
    lines = ["# 学习日志", ""]
    if not items:
        lines.append("暂无记录。")
    for it in items:
        at = str(it.get("at") or "")[:16].replace("T", " ")
        detail = f" — {it['detail']}" if it.get("detail") else ""
        lines.append(f"- {at} [{it['type']}] {it['title']}{detail}")
    return "\n".join(lines) + "\n"

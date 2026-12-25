"""Lightweight audit log for resource management actions.

Storage is delegated to the repository: in-memory list, or Postgres
`profile_event` rows with event_type='audit_log'.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List
from uuid import UUID

from app.repositories.vertical_loop_repository import repository

logger = logging.getLogger(__name__)


def log(user_id: UUID, action: str, **detail: Any) -> None:
    try:
        repository.append_audit_log(user_id, action, {k: v for k, v in detail.items() if v is not None})
    except Exception:
        logger.debug("Audit log failed for action=%s", action, exc_info=True)


def list_logs(user_id: UUID, limit: int = 50) -> List[Dict[str, Any]]:
    try:
        return repository.list_audit_logs(user_id, max(1, min(200, limit)))
    except Exception:
        return []

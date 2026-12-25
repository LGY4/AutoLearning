from __future__ import annotations

import os
from uuid import uuid4

import pytest

os.environ["MODEL_PROVIDER"] = "mock"
os.environ["REPOSITORY_BACKEND"] = "memory"
os.environ["RAG_BACKEND"] = "memory"

from app.core.config import get_settings
from app.services import embedding_service, library_assistant_service, resource_index_service


def test_persistent_resource_index_sync_and_search(monkeypatch, tmp_path) -> None:
    pytest.importorskip("chromadb")
    settings = get_settings()
    monkeypatch.setattr(settings, "chroma_persist_dir", str(tmp_path))

    def fake_embed(text: str):
        return [1.0, 0.0] if ("排序" in text or "整理数据" in text) else [0.0, 1.0]

    monkeypatch.setattr(embedding_service, "embed_text", fake_embed)
    monkeypatch.setattr(embedding_service, "get_embedding_status", lambda: {"active_mode": "local_sentence_transformers"})
    monkeypatch.setattr(library_assistant_service, "_is_mock", lambda: False)

    uid = uuid4()
    items = [
        {"resource_id": "r1", "title": "快速排序详解", "knowledge_point": "排序", "content_preview": "快速排序采用分治。", "tags": []},
        {"resource_id": "r2", "title": "栈与队列", "knowledge_point": "栈", "content_preview": "后进先出", "tags": []},
    ]
    assert resource_index_service.sync_user_resources(uid, items) is True

    hits = resource_index_service.search(uid, "整理数据", limit=5)
    assert hits and hits[0][0] == "r1"

    # Assistant semantic search uses the persistent index
    result = library_assistant_service.semantic_search(uid, "整理数据", limit=5, items=items)
    assert result and result[0]["resource_id"] == "r1"

    # Syncing a reduced list drops stale entries
    assert resource_index_service.sync_user_resources(uid, items[:1]) is True
    hits_after = resource_index_service.search(uid, "栈 后进先出", limit=5)
    assert not hits_after or all(rid != "r2" for rid, _ in hits_after)

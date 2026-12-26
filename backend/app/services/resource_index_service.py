"""Persistent vector index for personal resources (Chroma + local embeddings).

Used by the library assistant's semantic search. Syncs lazily from the user's
resource list (upsert new/changed texts by hash, drop removed ones) and falls
back gracefully when chromadb or embeddings are unavailable.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from typing import List, Optional, Tuple
from uuid import UUID

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_COLLECTION = "user_resources"


def _get_collection():
    try:
        import chromadb

        settings = get_settings()
        client = chromadb.PersistentClient(path=settings.chroma_persist_dir)
        return client.get_or_create_collection(_COLLECTION)
    except Exception:
        logger.debug("Chroma resource index unavailable", exc_info=True)
        return None


def _reset_collection():
    """Drop and recreate the collection (e.g. after an embedding dimension change)."""
    try:
        import chromadb

        settings = get_settings()
        client = chromadb.PersistentClient(path=settings.chroma_persist_dir)
        try:
            client.delete_collection(_COLLECTION)
        except Exception:
            pass
        return client.get_or_create_collection(_COLLECTION)
    except Exception:
        logger.debug("Chroma resource index reset failed", exc_info=True)
        return None


def _resource_text(item: dict) -> str:
    return " ".join([
        item.get("title") or "",
        item.get("knowledge_point") or "",
        item.get("content_preview") or "",
        " ".join(str(t) for t in (item.get("tags") or [])),
    ]).strip()[:1000]


def _enriched_text(item: dict) -> str:
    """Prefer full resource content (first 500 chars) when available, fallback to list preview."""
    rid = item.get("resource_id")
    if rid:
        try:
            from uuid import UUID

            from app.repositories.vertical_loop_repository import repository

            res = repository.get_resource(UUID(str(rid)))
            if res is not None and (res.content or "").strip():
                tags = " ".join(str(t) for t in ((res.metadata or {}).get("tags") or []))
                return " ".join([
                    res.title or "", res.knowledge_point or "", (res.content or "")[:500], tags,
                ]).strip()[:1000]
        except Exception:
            pass
    return _resource_text(item)


def _text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _embed(text: str):
    from app.services import embedding_service

    vec = embedding_service.embed_text(text[:1000])
    status = embedding_service.get_embedding_status()
    if status.get("active_mode") == "deterministic_fallback":
        return None
    return vec


def sync_user_resources(user_id: UUID, items: List[dict]) -> bool:
    """Index the user's resources: upsert new/changed texts, delete stale ones."""
    collection = _get_collection()
    if collection is None:
        return False
    uid = str(user_id)
    try:
        existing = collection.get(where={"user_id": uid}, include=["metadatas"])
        existing_meta = {
            cid: (meta or {})
            for cid, meta in zip(existing.get("ids", []), existing.get("metadatas", []))
        }
    except Exception:
        logger.debug("Chroma resource index get failed", exc_info=True)
        return False

    expected: dict[str, tuple[str, str]] = {}
    for item in items:
        rid = str(item.get("resource_id") or "")
        if not rid:
            continue
        text = _enriched_text(item)
        if text:
            expected[f"{uid}:{rid}"] = (rid, text)

    stale = [cid for cid in existing_meta if cid not in expected]
    if stale:
        try:
            collection.delete(ids=stale)
        except Exception:
            logger.debug("Chroma resource index delete failed", exc_info=True)

    ids, docs, vecs, metas = [], [], [], []
    for cid, (rid, text) in expected.items():
        if (existing_meta.get(cid) or {}).get("text_hash") == _text_hash(text):
            continue
        try:
            vec = _embed(text)
        except Exception:
            vec = None
        if vec is None:
            return False
        ids.append(cid)
        docs.append(text)
        vecs.append(vec)
        metas.append({"user_id": uid, "resource_id": rid, "text_hash": _text_hash(text)})

    if ids:
        try:
            collection.upsert(ids=ids, documents=docs, embeddings=vecs, metadatas=metas)
        except Exception:
            logger.warning("Chroma resource index upsert failed — rebuilding collection", exc_info=True)
            collection = _reset_collection()
            if collection is None:
                return False
            # Collection was recreated: re-index every expected resource
            ids, docs, vecs, metas = [], [], [], []
            for cid, (rid, text) in expected.items():
                try:
                    vec = _embed(text)
                except Exception:
                    vec = None
                if vec is None:
                    return False
                ids.append(cid)
                docs.append(text)
                vecs.append(vec)
                metas.append({"user_id": uid, "resource_id": rid, "text_hash": _text_hash(text)})
            if ids:
                try:
                    collection.upsert(ids=ids, documents=docs, embeddings=vecs, metadatas=metas)
                except Exception:
                    logger.debug("Chroma resource index rebuild upsert failed", exc_info=True)
                    return False
    return True


def search(user_id: UUID, query: str, limit: int = 6) -> Optional[List[Tuple[str, float]]]:
    """Return [(resource_id, similarity)] from the persistent index, or None if unavailable."""
    query = (query or "").strip()
    if not query:
        return []
    collection = _get_collection()
    if collection is None:
        return None
    try:
        vec = _embed(query[:500])
        if vec is None:
            return None
        count = collection.count()
        if count == 0:
            return []
        res = collection.query(
            query_embeddings=[vec],
            n_results=min(limit, count),
            where={"user_id": str(user_id)},
        )
    except Exception:
        logger.debug("Chroma resource index query failed", exc_info=True)
        return None

    ids = (res.get("ids") or [[]])[0]
    distances = (res.get("distances") or [[]])[0] or [0.0] * len(ids)
    metas = (res.get("metadatas") or [[]])[0] or [{}] * len(ids)
    out: List[Tuple[str, float]] = []
    for _cid, meta, dist in zip(ids, metas, distances):
        rid = (meta or {}).get("resource_id")
        # normalized vectors → squared L2 distance d² = 2 - 2·cos
        sim = 1.0 - float(dist) / 2.0
        if rid and sim > 0.35:
            out.append((str(rid), round(sim, 3)))
    return out


# ── Background incremental sync (triggered by resource mutations) ────

_sync_last: dict[str, float] = {}
_sync_lock = threading.Lock()
_SYNC_DEBOUNCE_SECONDS = 5.0


def _indexing_enabled() -> bool:
    try:
        return str(get_settings().model_provider).lower() != "mock"
    except Exception:
        return False


def _sync_worker(user_id: UUID) -> None:
    try:
        from app.repositories.vertical_loop_repository import repository

        items = repository.list_user_resources(user_id)
        sync_user_resources(user_id, items)
    except Exception:
        logger.debug("Background resource index sync failed", exc_info=True)


def schedule_sync(user_id: UUID) -> None:
    """Debounced background sync after resource writes (skipped under mock provider)."""
    if not _indexing_enabled():
        return
    key = str(user_id)
    now = time.monotonic()
    with _sync_lock:
        if now - _sync_last.get(key, 0.0) < _SYNC_DEBOUNCE_SECONDS:
            return
        _sync_last[key] = now
    threading.Thread(target=_sync_worker, args=(user_id,), daemon=True).start()

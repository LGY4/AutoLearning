"""FSRS spaced-repetition review queue for students.

Cards are keyed by knowledge point and persisted through the repository
(profile_event-backed on Postgres, dict in memory). Knowledge points from the
student's weak topics / profile dimensions without a card yet are offered as
new cards; users without a profile fall back to question-bank knowledge points.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List
from uuid import UUID

from app.repositories.vertical_loop_repository import repository
from app.services import spaced_repetition as fsrs

RATING_AGAIN = fsrs.RATING_AGAIN
RATING_HARD = fsrs.RATING_HARD
RATING_GOOD = fsrs.RATING_GOOD
RATING_EASY = fsrs.RATING_EASY
VALID_RATINGS = {RATING_AGAIN, RATING_HARD, RATING_GOOD, RATING_EASY}

_MAX_NEW_FALLBACK = 20


def _get_cards(user_id: UUID) -> dict[str, fsrs.CardState]:
    raw = repository.list_review_cards(user_id)
    cards: dict[str, fsrs.CardState] = {}
    for kp, data in raw.items():
        try:
            cards[kp] = fsrs.card_state_from_dict(data)
        except Exception:
            continue
    return cards


def _new_card() -> fsrs.CardState:
    return fsrs.CardState(due=datetime.now(timezone.utc))


def _candidate_knowledge_points(user_id: UUID) -> List[str]:
    """Knowledge points eligible to become new review cards."""
    candidates: List[str] = []
    profile = repository.get_profile(user_id)
    if profile:
        kp = profile.knowledge_profile
        names = list(kp.weak_topics or []) + list((kp.topic_dimensions or {}).keys())
        for name in names:
            if name and name not in candidates:
                candidates.append(name)
    if not candidates:
        for q in repository.list_questions():
            name = q.get("knowledge_point")
            if name and name not in candidates:
                candidates.append(name)
            if len(candidates) >= _MAX_NEW_FALLBACK:
                break
    return candidates


def _retrievability(state: fsrs.CardState, now: datetime) -> float:
    """Probability of recall right now (1.0 = just reviewed)."""
    if state.reps == 0 or state.stability <= 0 or not state.last_review:
        return 0.0
    elapsed_days = max((now - state.last_review).total_seconds() / 86400, 0.0)
    r = (1 + fsrs.FACTOR * elapsed_days / state.stability) ** fsrs.DECAY
    return round(max(0.0, min(1.0, r)), 3)


def _serialize(kp: str, state: fsrs.CardState, is_new: bool, now: datetime) -> dict:
    return {
        "knowledge_point": kp,
        "due": state.due.isoformat(),
        "is_new": is_new,
        "reps": state.reps,
        "lapses": state.lapses,
        "stability": round(state.stability, 2),
        "difficulty": round(state.difficulty, 2),
        "retrievability": _retrievability(state, now) if not is_new else 0.0,
        "last_rating": state.last_rating,
    }


def get_due_reviews(user_id: UUID, limit: int = 20, include_new: bool = True) -> dict:
    """Return due and new review cards, most overdue first."""
    now = datetime.now(timezone.utc)
    cards = _get_cards(user_id)

    due_cards = sorted(
        ((state.due, kp, state) for kp, state in cards.items() if state.due <= now),
        key=lambda item: item[0],
    )
    items = [_serialize(kp, state, False, now) for _, kp, state in due_cards[:limit]]

    remaining = max(0, limit - len(items))
    new_candidates = [kp for kp in _candidate_knowledge_points(user_id) if kp not in cards]
    if include_new and remaining > 0:
        for kp in new_candidates[:remaining]:
            items.append(_serialize(kp, _new_card(), True, now))

    stats = fsrs.get_review_stats(cards)
    stats["new_available"] = len(new_candidates)
    return {
        "items": items,
        "stats": stats,
        "total_cards": len(cards),
        "server_time": now.isoformat(),
    }


def rate_review(user_id: UUID, knowledge_point: str, rating: int) -> dict:
    """Apply an FSRS rating (1=Again, 2=Hard, 3=Good, 4=Easy) and persist the card."""
    kp = (knowledge_point or "").strip()
    if not kp:
        raise ValueError("knowledge_point is required")
    if rating not in VALID_RATINGS:
        raise ValueError("rating must be 1-4")

    now = datetime.now(timezone.utc)
    cards = _get_cards(user_id)
    state = cards.get(kp) or _new_card()
    updated = fsrs.review_card(state, rating)
    repository.save_review_card(user_id, kp, fsrs.card_state_to_dict(updated))

    interval_days = max((updated.due - now).total_seconds() / 86400, 0.0)
    return {
        "knowledge_point": kp,
        "rating": rating,
        "card": _serialize(kp, updated, False, now),
        "next_review": updated.due.isoformat(),
        "interval_days": round(interval_days, 2),
    }


def get_review_summary(user_id: UUID) -> dict:
    """Overview for the review tab: due counts, upcoming cards and stats."""
    now = datetime.now(timezone.utc)
    cards = _get_cards(user_id)
    stats = fsrs.get_review_stats(cards)
    new_available = len([kp for kp in _candidate_knowledge_points(user_id) if kp not in cards])
    stats["new_available"] = new_available

    upcoming = sorted(
        ((state.due, kp, state) for kp, state in cards.items() if state.due > now),
        key=lambda item: item[0],
    )[:5]
    return {
        "stats": stats,
        "total_cards": len(cards),
        "upcoming": [_serialize(kp, state, False, now) for _, kp, state in upcoming],
    }


def list_cards(user_id: UUID) -> List[dict]:
    """All persisted review cards for a user (serialized)."""
    now = datetime.now(timezone.utc)
    cards = _get_cards(user_id)
    return [_serialize(kp, state, False, now) for kp, state in cards.items()]


def ensure_card(user_id: UUID, knowledge_point: str) -> dict:
    """Create a due-now card for a knowledge point if it does not exist yet."""
    kp = (knowledge_point or "").strip()
    if not kp:
        raise ValueError("knowledge_point is required")
    if len(kp) > 80:
        raise ValueError("knowledge_point too long")
    now = datetime.now(timezone.utc)
    cards = _get_cards(user_id)
    state = cards.get(kp)
    created = state is None
    if state is None:
        state = _new_card()
        repository.save_review_card(user_id, kp, fsrs.card_state_to_dict(state))
    result = _serialize(kp, state, state.reps == 0, now)
    result["created"] = created
    return result

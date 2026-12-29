import json

import redis

from app.core.config import settings

# Lazy-loaded singleton — separate from memory.py's chat history client
# so booking state and conversation history stay logically distinct,
# even though they share the same Redis instance.
_redis: redis.Redis | None = None

# TTL for an in-progress booking: 1 hour. If the user abandons a partial
# booking, it expires instead of lingering forever.
PENDING_TTL_SECONDS = 3_600


def _get_redis() -> redis.Redis:
    """Return a shared Redis client instance."""
    global _redis
    if _redis is None:
        _redis = redis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis


def _key(session_id: str) -> str:
    """Build the Redis key for a session's in-progress booking."""
    return f"booking_pending:{session_id}"


def _recent_confirmation_key(session_id: str) -> str:
    """Build the Redis key for a booking confirmed on the previous turn."""
    return f"booking_recent_confirmation:{session_id}"


def get_pending_booking(session_id: str) -> dict[str, str | None]:
    """
    Retrieve the partially-filled booking slots for a session.

    Returns:
        Dict with keys name/email/date/time, values are str or None.
        Returns all-None dict if no pending booking exists.
    """
    raw = _get_redis().get(_key(session_id))
    if raw:
        return json.loads(raw)
    return {"name": None, "email": None, "date": None, "time": None}


def has_pending_booking(session_id: str) -> bool:
    """Return whether this session has an active appointment flow, even if empty."""
    return bool(_get_redis().exists(_key(session_id)))


def save_pending_booking(session_id: str, state: dict[str, str | None]) -> None:
    """Persist the current (possibly still incomplete) booking slots."""
    _get_redis().set(_key(session_id), json.dumps(state), ex=PENDING_TTL_SECONDS)


def clear_pending_booking(session_id: str) -> None:
    """Delete in-progress booking slots — call after a booking completes."""
    _get_redis().delete(_key(session_id))


def clear_booking_state(session_id: str) -> None:
    """Delete unfinished booking slots and any immediate correction context."""
    client = _get_redis()
    client.delete(_key(session_id))
    client.delete(_recent_confirmation_key(session_id))


def save_recent_confirmation(session_id: str, booking_id: int) -> None:
    """Allow one immediate follow-up correction to a confirmed booking."""
    _get_redis().set(
        _recent_confirmation_key(session_id),
        str(booking_id),
        ex=PENDING_TTL_SECONDS,
    )


def consume_recent_confirmation(session_id: str) -> int | None:
    """Atomically consume the prior-turn booking correction context."""
    raw = _get_redis().getdel(_recent_confirmation_key(session_id))
    return int(raw) if raw is not None else None

"""Pending write actions per chat, kept between turns.

The teacher confirms in the next request, after this turn's session is gone, so proposals
live here for PENDING_TTL_S. In-process: run one replica, or move this to Redis.
"""

import time

PENDING_TTL_S = 30 * 60
_store: dict[str, tuple[float, dict[str, str]]] = {}


def load(chat_key: str) -> dict[str, str]:
    entry = _store.get(chat_key)
    if not entry or time.monotonic() - entry[0] > PENDING_TTL_S:
        _store.pop(chat_key, None)
        return {}
    return dict(entry[1])


def save(chat_key: str, pending: dict[str, str]) -> None:
    if pending:
        _store[chat_key] = (time.monotonic(), dict(pending))
    else:
        _store.pop(chat_key, None)


def clear() -> None:
    _store.clear()

"""Confirm-before-write. Every Zuro write tool goes through `gate`.

First call (confirmed=False): records the exact action and returns a read-back for the
teacher. Second call (confirmed=True, same arguments): runs only if that action was read
back earlier in this chat. The model can't skip the read-back by passing confirmed=True.
"""

import hashlib
import json
from typing import Any

PENDING = "_pending_actions"


def action_id(action: str, args: dict[str, Any]) -> str:
    raw = action + json.dumps(args, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def gate(
    state: Any, action: str, args: dict[str, Any], read_back: str, confirmed: bool
) -> dict | None:
    """Returns a response for the model, or None when the write may run now."""
    aid = action_id(action, args)
    pending = dict(state.get(PENDING, {}))
    if not confirmed:
        pending[aid] = read_back
        state[PENDING] = pending
        return {
            "status": "needs_confirmation",
            "action_id": aid,
            "read_back": read_back,
            "next": (
                "Read this back to the teacher. "
                "Call again with confirmed=true only after they say yes."
            ),
        }
    if aid not in pending:
        return {
            "status": "refused",
            "reason": "This exact action was not read back yet. Call without confirmed first.",
        }
    pending.pop(aid)
    state[PENDING] = pending
    return None

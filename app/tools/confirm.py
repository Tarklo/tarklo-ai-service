"""Confirm-before-write. Every Zuro write tool goes through `gate`.

Text chat: the first call (confirmed=False) records the exact action and returns a read-back
for the teacher. A second call (confirmed=True, same arguments) runs only if that action was
read back earlier in this chat. The model can't skip the read-back by passing confirmed=True.

Voice call: nothing is ever written. Every write becomes a proposal (the exact action and its
arguments) that tarklo-server saves in the chat as an approval card; the teacher approves or
rejects it there after the call, and approval runs it through `run_approved` (no model).
"""

import hashlib
import json
from typing import Any

PENDING = "_pending_actions"

# Session state key: set for a voice call, where writes are proposed instead of asked about.
VOICE = "_voice_call"


def action_id(action: str, args: dict[str, Any]) -> str:
    raw = action + json.dumps(args, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def gate(
    state: Any, action: str, args: dict[str, Any], read_back: str, confirmed: bool
) -> dict | None:
    """Returns a response for the model, or None when the write may run now."""
    aid = action_id(action, args)
    if state.get(VOICE):
        return {
            "status": "proposed",
            "action_id": aid,
            "action": action,
            "args": args,
            "read_back": read_back,
            "next": (
                "Nothing has been changed. Don't ask for a yes. Tell the teacher in one short "
                "sentence what you've prepared and that it is waiting for them to approve in "
                "the chat after the call."
            ),
        }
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

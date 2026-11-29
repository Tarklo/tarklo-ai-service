"""Run an agent or workflow for one request, with the chat history the server sends.

tarklo-server owns chat storage, so each request gets a fresh in-memory session seeded with
the history and the per-chat state (user token, pending confirmations), and the session is
dropped afterwards.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.events.event import Event
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.runtime import pending
from app.tools.confirm import PENDING
from app.tools.server import USER_TOKEN

APP_NAME = "tarklo"
sessions = InMemorySessionService()
_runners: dict[str, Runner] = {}


@dataclass
class Turn:
    role: Literal["user", "assistant"]
    text: str


def runner_for(node: Any) -> Runner:
    """One Runner per agent or workflow, keyed by its name."""
    if node.name not in _runners:
        _runners[node.name] = Runner(app_name=APP_NAME, node=node, session_service=sessions)
    return _runners[node.name]


def user_content(text: str, parts: list[types.Part] | None = None) -> types.Content:
    return types.Content(role="user", parts=[*(parts or []), types.Part(text=text)])


async def run(
    node: Any,
    *,
    user_id: str,
    message: types.Content,
    history: list[Turn] | None = None,
    state: dict[str, Any] | None = None,
    user_token: str = "",
    chat_key: str | None = None,
    stream: bool = True,
) -> AsyncIterator[Event]:
    """Yield ADK events for one turn. Pending confirmations persist under `chat_key`."""
    seed = {**(state or {}), USER_TOKEN: user_token}
    if chat_key:
        seed[PENDING] = pending.load(chat_key)
    session = await sessions.create_session(
        app_name=APP_NAME, user_id=user_id, session_id=uuid.uuid4().hex, state=seed
    )
    for turn in history or []:
        role = "user" if turn.role == "user" else "model"
        author = "user" if turn.role == "user" else node.name
        event = Event(
            author=author,
            invocation_id="history",
            content=types.Content(role=role, parts=[types.Part(text=turn.text)]),
        )
        await sessions.append_event(session, event)

    config = RunConfig(streaming_mode=StreamingMode.SSE if stream else StreamingMode.NONE)
    try:
        async for event in runner_for(node).run_async(
            user_id=user_id, session_id=session.id, new_message=message, run_config=config
        ):
            yield event
    finally:
        if chat_key:
            done = await sessions.get_session(
                app_name=APP_NAME, user_id=user_id, session_id=session.id
            )
            if done:
                pending.save(chat_key, done.state.get(PENDING, {}))
        await sessions.delete_session(app_name=APP_NAME, user_id=user_id, session_id=session.id)

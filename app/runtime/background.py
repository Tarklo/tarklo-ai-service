"""Work Zuro finishes after the reply, or the voice call, that started it has ended.

A slow tool (the practice-set builder takes 20 to 60 seconds) starts a job here and returns at
once, so the teacher can hang up or leave the page. The job outlives the request: it is not
tied to the reply stream or the live session, both of which cancel their tasks when the
teacher goes. When it finishes, the result goes to tarklo-server, which saves it as a Zuro
message in the chat and puts a notification in the teacher's bell.

Jobs live in this process. A restart loses the ones still running; that is acceptable for work
that takes a minute and that the teacher can ask for again.
"""

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

# Session state key: the chat the request belongs to, so a background job knows where its
# result goes. Set by the routers; absent for requests with no stored chat.
CHAT_ID = "_chat_id"

RESULT_PATH = "/api/v1/internal/zuro/results"

_jobs: set[asyncio.Task[Any]] = set()

# Tests swap these to capture results instead of posting them, and to skip the retry pause.
transport: httpx.AsyncBaseTransport | None = None
pause = asyncio.sleep


def spawn(job: Coroutine[Any, Any, Any], *, name: str = "zuro-job") -> asyncio.Task[Any]:
    """Run `job` detached. A reference is kept until it ends so it isn't garbage-collected."""
    task = asyncio.create_task(job, name=name)
    _jobs.add(task)
    task.add_done_callback(_finished)
    return task


def _finished(task: asyncio.Task[Any]) -> None:
    _jobs.discard(task)
    if not task.cancelled() and task.exception() is not None:
        log.error("background job %s failed", task.get_name(), exc_info=task.exception())


def running() -> int:
    return len(_jobs)


async def drain() -> None:
    """Wait for every running job (tests, and a graceful shutdown)."""
    while _jobs:
        await asyncio.gather(*list(_jobs), return_exceptions=True)


async def post_result(
    *,
    chat_id: str,
    user_id: str,
    text: str,
    steps: list[str] | None = None,
    card: dict[str, Any] | None = None,
    title: str = "",
    body: str = "",
    attempts: int = 3,
) -> bool:
    """Send a finished job to tarklo-server. Retries a few times; reports whether it landed."""
    settings = get_settings()
    try:
        chat = int(chat_id)
    except (TypeError, ValueError):
        log.warning("background result for a chat with no id (%r) dropped", chat_id)
        return False
    payload: dict[str, Any] = {
        "chatId": chat,
        "userId": user_id,
        "text": text,
        "steps": steps or [],
        "title": title,
        "body": body,
    }
    if card:
        payload["card"] = card
    headers = {"X-Internal-Token": settings.internal_token}
    url = settings.tarklo_server_url.rstrip("/") + RESULT_PATH
    for attempt in range(attempts):
        try:
            async with httpx.AsyncClient(
                timeout=settings.server_timeout_s, transport=transport
            ) as client:
                r = await client.post(url, json=payload, headers=headers)
            if r.status_code < 400:
                return True
            if r.status_code < 500:
                # Refused for good (the chat was deleted, a bad token): retrying won't help.
                log.warning(
                    "tarklo-server refused a background result: %s %s", r.status_code, r.text
                )
                return False
        except httpx.HTTPError as e:
            log.warning("posting a background result failed: %s", e)
        if attempt + 1 < attempts:
            await pause(2**attempt)
    return False

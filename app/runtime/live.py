"""Bridge a WebSocket to an ADK live session (Gemini Live). Protocol: docs/streaming.md.

Client → service: binary PCM16 16 kHz mono; {"type": "text", "text"}; {"type": "end"}.
Service → client: binary PCM16 24 kHz mono; JSON transcript_in / transcript_out / step / card /
needs_confirmation / interrupted / turn_complete / error.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from fastapi import WebSocket, WebSocketDisconnect
from google.adk.agents.run_config import RunConfig
from google.adk.events.event import Event
from google.adk.live.live_request_queue import LiveRequestQueue
from google.genai import types

from app.providers.specs import ProviderError
from app.runtime import pending
from app.runtime.runner import APP_NAME, runner_for, sessions
from app.runtime.sse import slow_calls, tool_payloads
from app.tools.confirm import PENDING, VOICE
from app.tools.server import USER_TOKEN

log = logging.getLogger(__name__)

INPUT_MIME = "audio/pcm;rate=16000"


class LiveRunner(Protocol):
    def run_live(self, **kw: Any) -> AsyncIterator[Event]: ...


def live_run_config() -> RunConfig:
    return RunConfig(
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )


def event_messages(event: Event) -> list[bytes | dict[str, Any]]:
    """What one live event sends to the client: audio bytes and JSON messages, in order."""
    out: list[bytes | dict[str, Any]] = []
    if event.input_transcription and event.input_transcription.text:
        t = event.input_transcription
        out.append({"type": "transcript_in", "text": t.text, "final": bool(t.finished)})
    if event.output_transcription and event.output_transcription.text:
        t = event.output_transcription
        out.append({"type": "transcript_out", "text": t.text, "final": bool(t.finished)})
    if event.content and event.content.parts:
        for part in event.content.parts:
            blob = part.inline_data
            if blob and blob.data and (blob.mime_type or "").startswith("audio/"):
                out.append(blob.data)
    for name, data in tool_payloads(event):
        out.append({"type": name, **data})
    # A slow tool has started: tell the client so it can say Zuro is working (the voice goes quiet
    # while it runs). It is cleared by the next step, card, confirmation, speech or turn end.
    for tool in slow_calls(event):
        out.append({"type": "working", "tool": tool})
    if event.interrupted:
        out.append({"type": "interrupted"})
    if event.turn_complete:
        out.append({"type": "turn_complete"})
    return out


# ---- Notes from background work, spoken during an open call ----

# How long after the teacher's last words a note waits, so Zuro doesn't cut them off.
HEARD_GAP_S = 1.5
NOTE_PREFIX = "[Background result, not the teacher] "


@dataclass
class LiveSlot:
    """One open voice call: its request queue and whether Zuro is free to speak.

    Zuro is busy from its first output of a turn until turn_complete (or an interruption), and
    for HEARD_GAP_S after the teacher's last words. A note that arrives while Zuro is busy waits
    and goes out as soon as it is free.
    """

    queue: Any
    in_turn: bool = False
    heard_at: float = 0.0
    notes: list[str] = field(default_factory=list)
    _timer: Any = None

    def idle(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        return not self.in_turn and now - self.heard_at >= HEARD_GAP_S

    def observe(self, event: Event) -> None:
        """Keeps track of the turn from one live event, and sends waiting notes once free."""
        if event.input_transcription and event.input_transcription.text:
            self.heard_at = time.monotonic()
        model_out = bool(event.output_transcription and event.output_transcription.text) or bool(
            event.content and event.content.role == "model" and event.content.parts
        )
        if model_out:
            self.in_turn = True
        if event.turn_complete or event.interrupted:
            self.in_turn = False
            self.flush()

    def note(self, text: str) -> None:
        self.notes.append(text)
        self.flush()

    def flush(self) -> None:
        if not self.notes or self.in_turn:
            return
        wait = HEARD_GAP_S - (time.monotonic() - self.heard_at)
        if wait > 0:
            # The teacher just spoke: try again once the gap has passed.
            if self._timer is None:
                loop = asyncio.get_running_loop()
                self._timer = loop.call_later(wait, self._retry)
            return
        text = "\n".join(self.notes)
        self.notes.clear()
        self.in_turn = True  # Zuro is about to answer the note.
        self.queue.send_content(
            types.Content(role="user", parts=[types.Part(text=NOTE_PREFIX + text)])
        )

    def _retry(self) -> None:
        self._timer = None
        self.flush()

    def close(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


# Open calls by chat key ("zuro:<chatId>"). One process holds both the calls and the background
# jobs (a single uvicorn worker); with more workers a note would be missed and the bell still
# carries the result.
_open: dict[str, LiveSlot] = {}


def announce(chat_key: str, text: str) -> bool:
    """Has Zuro say `text` in the open call for this chat, when it is free. False when there is
    no open call (the teacher left; the bell tells them instead)."""
    slot = _open.get(chat_key)
    if slot is None:
        return False
    slot.note(text)
    return True


async def bridge(
    ws: WebSocket,
    *,
    node: Any,
    user_id: str,
    state: dict[str, Any],
    user_token: str,
    chat_key: str,
    runner: LiveRunner | None = None,
) -> None:
    """Run one live session until the client ends it or disconnects. `ws` is already accepted."""
    seed = {**state, USER_TOKEN: user_token, PENDING: pending.load(chat_key), VOICE: True}
    session = await sessions.create_session(
        app_name=APP_NAME, user_id=user_id, session_id=uuid.uuid4().hex, state=seed
    )
    queue = LiveRequestQueue()
    runner = runner or runner_for(node)
    slot = LiveSlot(queue)
    _open[chat_key] = slot

    async def upstream() -> None:
        """Client → model."""
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes") is not None:
                    queue.send_realtime(types.Blob(mime_type=INPUT_MIME, data=msg["bytes"]))
                    continue
                try:
                    data = json.loads(msg.get("text") or "{}")
                except ValueError:
                    continue
                if data.get("type") == "text" and data.get("text"):
                    content = types.Content(role="user", parts=[types.Part(text=data["text"])])
                    queue.send_content(content)
                elif data.get("type") == "end":
                    return
        except WebSocketDisconnect:
            return

    async def downstream() -> None:
        """Model → client."""
        async for event in runner.run_live(
            user_id=user_id,
            session_id=session.id,
            live_request_queue=queue,
            run_config=live_run_config(),
        ):
            slot.observe(event)
            for item in event_messages(event):
                if isinstance(item, bytes):
                    await ws.send_bytes(item)
                else:
                    await ws.send_text(json.dumps(item, ensure_ascii=False))

    up = asyncio.create_task(upstream())
    down = asyncio.create_task(downstream())
    try:
        done, _ = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
        if down in done and down.exception():
            raise down.exception()
    except ProviderError as e:
        await _send_error(ws, "ai_unavailable", str(e))
    except Exception:  # noqa: BLE001 - tell the client before closing
        log.exception("live session failed")
        await _send_error(ws, "ai_unavailable", "Voice is unavailable right now.")
    finally:
        slot.close()
        if _open.get(chat_key) is slot:
            del _open[chat_key]
        queue.close()
        for task in (up, down):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        done_session = await sessions.get_session(
            app_name=APP_NAME, user_id=user_id, session_id=session.id
        )
        if done_session:
            pending.save(chat_key, done_session.state.get(PENDING, {}))
        await sessions.delete_session(app_name=APP_NAME, user_id=user_id, session_id=session.id)
        with contextlib.suppress(Exception):
            await ws.close()


async def _send_error(ws: WebSocket, code: str, message: str) -> None:
    with contextlib.suppress(Exception):
        await ws.send_text(json.dumps({"type": "error", "code": code, "message": message}))

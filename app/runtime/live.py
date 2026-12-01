"""Bridge a WebSocket to an ADK live session (Gemini Live). Protocol: docs/streaming.md.

Client → service: binary PCM16 16 kHz mono; {"type": "text", "text"}; {"type": "end"}.
Service → client: binary PCM16 24 kHz mono; JSON transcript_in / transcript_out / step / card /
needs_confirmation / interrupted / turn_complete / error.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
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
from app.tools.confirm import PENDING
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
    seed = {**state, USER_TOKEN: user_token, PENDING: pending.load(chat_key)}
    session = await sessions.create_session(
        app_name=APP_NAME, user_id=user_id, session_id=uuid.uuid4().hex, state=seed
    )
    queue = LiveRequestQueue()
    runner = runner or runner_for(node)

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

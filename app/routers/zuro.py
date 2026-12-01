"""Zuro replies for teachers. tarklo-server stores the chat; this service writes the replies.

POST /v1/zuro/reply streams Server-Sent Events; WS /v1/zuro/live runs a Gemini Live voice
session. Both follow docs/streaming.md.
"""

import hmac
import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, WebSocket, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.graphs import zuro as zuro_graph
from app.providers.specs import ProviderError
from app.runtime import live
from app.runtime.runner import Turn, run, user_content
from app.runtime.sse import reply_stream, sse
from app.tools import zuro as teacher_tools

router = APIRouter(prefix="/v1/zuro", tags=["zuro"])
# The WebSocket checks X-Internal-Token itself, so it sits outside the HTTP auth dependency.
live_router = APIRouter(prefix="/v1/zuro", tags=["zuro"])

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class ChatTurn(BaseModel):
    role: Literal["teacher", "zuro"]
    text: str


class ContextChip(BaseModel):
    kind: Literal["class", "student", "assignment", "document"]
    id: str
    label: str


class ReplyRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    chat_id: str = Field(alias="chatId")
    user_id: str = Field(alias="userId")
    history: list[ChatTurn] = []
    message: str
    context: list[ContextChip] = []


def turns(history: list[ChatTurn]) -> list[Turn]:
    return [Turn("user" if t.role == "teacher" else "assistant", t.text) for t in history]


async def _reply_events(req: ReplyRequest, user_token: str):
    try:
        agent = zuro_graph.zuro_agent()
    except ProviderError as e:
        yield sse("error", {"code": "ai_unavailable", "message": str(e)})
        return
    events = run(
        agent,
        user_id=req.user_id,
        message=user_content(req.message),
        history=turns(req.history),
        state=zuro_graph.chat_state([c.model_dump() for c in req.context], req.chat_id),
        user_token=user_token,
        chat_key=f"zuro:{req.chat_id}",
    )
    timeout = get_settings().request_timeout_s
    async for chunk in reply_stream(events, speakers={zuro_graph.TEXT_NAME}, timeout_s=timeout):
        yield chunk


@router.post(
    "/reply",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def reply(
    req: ReplyRequest,
    x_user_token: Annotated[str, Header()] = "",
) -> StreamingResponse:
    """Zuro's reply to the teacher's message, streamed as SSE (see docs/streaming.md)."""
    return StreamingResponse(
        _reply_events(req, x_user_token), media_type="text/event-stream", headers=SSE_HEADERS
    )


class ApprovedAction(BaseModel):
    action: str
    args: dict[str, Any] = {}


@router.post("/actions/run")
async def run_action(req: ApprovedAction, x_user_token: Annotated[str, Header()] = "") -> dict:
    """Carry out a write the teacher approved in the chat (a voice-call proposal).

    tarklo-server calls this once the teacher presses Approve on the card; it runs as the teacher.
    Answers {"ok": true, "result"} or {"ok": false, "error"}.
    """
    result = await teacher_tools.run_approved(req.action, req.args, x_user_token)
    if isinstance(result, dict) and result.get("error"):
        return {"ok": False, "error": str(result["error"])}
    return {"ok": True, "result": result}


def _token_ok(given: str | None) -> bool:
    settings = get_settings()
    if not settings.internal_token:
        return settings.is_development
    return bool(given) and hmac.compare_digest(given, settings.internal_token)


def _chips(raw: str) -> list[dict]:
    """The chat's attached context, as tarklo-server sends it (a JSON list), or none."""
    if not raw:
        return []
    try:
        chips = json.loads(raw)
    except ValueError:
        return []
    out = []
    for c in chips if isinstance(chips, list) else []:
        try:
            out.append(ContextChip.model_validate(c).model_dump())
        except ValueError:
            continue
    return out


@live_router.websocket("/live")
async def live_session(ws: WebSocket, chatId: str, userId: str, context: str = "") -> None:  # noqa: N803
    """Zuro by voice on Gemini Live. Protocol in docs/streaming.md."""
    if not _token_ok(ws.headers.get("x-internal-token")):
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await ws.accept()
    try:
        agent = zuro_graph.zuro_live_agent()
    except ProviderError as e:
        await live._send_error(ws, "ai_unavailable", str(e))
        await ws.close()
        return
    await live.bridge(
        ws,
        node=agent,
        user_id=userId,
        state=zuro_graph.chat_state(_chips(context), chatId),
        user_token=ws.headers.get("x-user-token", ""),
        chat_key=f"zuro:{chatId}",
    )

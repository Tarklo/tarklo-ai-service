"""Pilo replies for students, streamed as Server-Sent Events (docs/streaming.md).

The hint only streams after the answer-leak guard approves it.
"""

import base64
import binascii
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.graphs import pilo as pilo_graph
from app.providers.specs import ProviderError
from app.runtime.runner import Turn, run, user_content
from app.runtime.sse import reply_stream, sse

router = APIRouter(prefix="/v1/pilo", tags=["pilo"])

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
HISTORY_TURNS = 10
MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024


class PiloTurn(BaseModel):
    role: Literal["student", "pilo"]
    text: str


class Attachment(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mime_type: str = Field(alias="mimeType")
    data: str = Field(description="base64")


class PiloReplyRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    chat_id: str = Field(alias="chatId")
    user_id: str = Field(alias="userId")
    history: list[PiloTurn] = []
    message: str
    assignment_id: int | None = Field(None, alias="assignmentId")
    question_id: int | None = Field(None, alias="questionId")
    attachments: list[Attachment] = []


def attachment_parts(items: list[Attachment]) -> list[types.Part]:
    parts = []
    for a in items:
        if not (a.mime_type.startswith("image/") or a.mime_type == "application/pdf"):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"unsupported attachment {a.mime_type}"
            )
        try:
            raw = base64.b64decode(a.data, validate=True)
        except (binascii.Error, ValueError) as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "attachment is not base64") from e
        if len(raw) > MAX_ATTACHMENT_BYTES:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "attachment is too large")
        parts.append(types.Part(inline_data=types.Blob(mime_type=a.mime_type, data=raw)))
    return parts


def history_text(history: list[PiloTurn]) -> str:
    recent = history[-HISTORY_TURNS:]
    lines = [f"{'Student' if t.role == 'student' else 'Pilo'}: {t.text}" for t in recent]
    return "\n".join(lines) or "(this is the first message)"


async def _reply_events(req: PiloReplyRequest, parts: list[types.Part], user_token: str):
    try:
        workflow = pilo_graph.pilo_workflow_cached()
    except ProviderError as e:
        yield sse("error", {"code": "ai_unavailable", "message": str(e)})
        return
    events = run(
        workflow,
        user_id=req.user_id,
        message=user_content(req.message, parts),
        history=[Turn("user" if t.role == "student" else "assistant", t.text) for t in req.history],
        state={
            pilo_graph.HISTORY: history_text(req.history),
            pilo_graph.ASSIGNMENT_ID: req.assignment_id,
            pilo_graph.QUESTION_ID: req.question_id,
        },
        user_token=user_token,
    )
    timeout = get_settings().request_timeout_s
    async for chunk in reply_stream(
        events, speakers={pilo_graph.SPEAKER}, chunk_final=True, timeout_s=timeout
    ):
        yield chunk


@router.post(
    "/reply",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def reply(
    req: PiloReplyRequest,
    x_user_token: Annotated[str, Header()] = "",
) -> StreamingResponse:
    """Pilo's hint for the student's message, streamed as SSE (see docs/streaming.md)."""
    parts = attachment_parts(req.attachments)
    return StreamingResponse(
        _reply_events(req, parts, x_user_token), media_type="text/event-stream", headers=SSE_HEADERS
    )

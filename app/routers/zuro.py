"""Zuro replies for teachers. tarklo-server stores the chat; this service writes the replies.

The reply streams back as Server-Sent Events so the server can pass tokens on to the browser.
The model call is not wired up yet: the stub streams a fixed placeholder.
"""

import json
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/v1/zuro", tags=["zuro"])


class ChatTurn(BaseModel):
    role: Literal["teacher", "zuro"]
    text: str


class ReplyRequest(BaseModel):
    chat_id: str = Field(alias="chatId")
    user_id: str = Field(alias="userId")
    history: list[ChatTurn] = []
    message: str


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def placeholder_reply(req: ReplyRequest) -> AsyncIterator[str]:
    for token in ["Zuro ", "is ", "not ", "connected ", "yet."]:
        yield sse("token", {"text": token})
    yield sse("done", {"chatId": req.chat_id})


@router.post(
    "/reply",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def reply(req: ReplyRequest) -> StreamingResponse:
    return StreamingResponse(placeholder_reply(req), media_type="text/event-stream")

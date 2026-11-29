"""A scripted model for tests and offline development (TEXT_PROVIDER=fake).

Replies come from FakeLlm.script, keyed by model role, in order ("*" matches any role).
With no script the model echoes the last user text. A reply may be text or a function call:
    FakeLlm.script["variants"] = ['{"variants": []}']
    FakeLlm.script["zuro"] = [FakeCall("list_classes", {}), "You teach 9B."]
"""

import asyncio
from collections import defaultdict
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, ClassVar

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types


@dataclass
class FakeCall:
    name: str
    args: dict[str, Any] = field(default_factory=dict)


class FakeLlm(BaseLlm):
    role: str = "*"
    script: ClassVar[dict[str, list[str | FakeCall]]] = defaultdict(list)
    seen: ClassVar[list[LlmRequest]] = []
    # Seconds between streamed chunks, so tests can see tokens arrive over time.
    delay: ClassVar[float] = 0.0

    @classmethod
    def reset(cls) -> None:
        cls.script = defaultdict(list)
        cls.seen = []
        cls.delay = 0.0

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse]:
        FakeLlm.seen.append(llm_request)
        queue = FakeLlm.script.get(self.role) or FakeLlm.script.get("*")
        reply: str | FakeCall = queue.pop(0) if queue else _last_user_text(llm_request)
        if isinstance(reply, FakeCall):
            part = types.Part(function_call=types.FunctionCall(name=reply.name, args=reply.args))
            yield LlmResponse(content=types.Content(role="model", parts=[part]))
            return
        if stream:
            for word in reply.split(" "):
                if FakeLlm.delay:
                    await asyncio.sleep(FakeLlm.delay)
                chunk = types.Content(role="model", parts=[types.Part(text=word + " ")])
                yield LlmResponse(content=chunk, partial=True)
        final = types.Content(role="model", parts=[types.Part(text=reply)])
        yield LlmResponse(content=final, partial=False, turn_complete=True)


def _last_user_text(req: LlmRequest) -> str:
    for content in reversed(req.contents or []):
        if content.role == "user":
            return "".join(p.text or "" for p in content.parts or [])
    return ""

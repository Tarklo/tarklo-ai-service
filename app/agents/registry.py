"""All standalone agents, and how to run one.

`run_agent(name, payload)` runs an agent outside a chat: the agent is wrapped in a one-node
Workflow (a single-turn agent can't be a Runner's root), the final structured output is parsed
into the agent's Output model, and the agent's `check` (if any) settles it in Python.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import cache
from typing import Any

from google.adk import Workflow
from google.adk.agents.llm_agent import LlmAgent
from google.genai import types
from pydantic import BaseModel, ValidationError

from app.agents import (
    attendance,
    doubt_groups,
    doubt_reply,
    extractor,
    marking,
    mistakes,
    notes,
    report_narrator,
    splitter,
    variants,
)
from app.config import get_settings
from app.runtime.runner import run, user_content


class AgentOutputError(RuntimeError):
    """The model's reply didn't match the agent's output schema."""


@dataclass
class AgentDef:
    name: str
    description: str
    role: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    build: Callable[[], LlmAgent]
    # Settle the model's output in Python (re-check numbers, clamp marks, drop unknown ids).
    check: Callable[[Any, Any], Any] | None = None
    # Files to attach to the message (e.g. the extractor's PDF), and the text sent with them.
    attachments: Callable[[Any], list[types.Part]] | None = None
    message_text: Callable[[Any], str] | None = None
    # A custom runner for agents whose API input isn't one model call (marking batches).
    runner: Callable[..., Awaitable[BaseModel]] | None = None


def _def(module: Any, **extra: Any) -> AgentDef:
    return AgentDef(
        name=module.NAME,
        description=module.DESCRIPTION,
        role=module.NAME,
        input_model=module.Input,
        output_model=module.Output,
        build=module.build,
        check=getattr(module, "check", None),
        **extra,
    )


@cache
def _wrapped(name: str) -> Workflow:
    """A one-node workflow around a fresh instance of the agent, built once per process."""
    return Workflow(name=f"{name}_run", edges=[("START", AGENTS[name].build())])


def reset_cache() -> None:
    """Rebuild agents on next use (tests change models between runs)."""
    _wrapped.cache_clear()


async def _call(
    name: str,
    output_model: type[BaseModel],
    text: str,
    parts: list[types.Part] | None,
    user_id: str,
    user_token: str,
) -> BaseModel:
    final: Any = None
    try:
        async for event in run(
            _wrapped(name),
            user_id=user_id,
            message=user_content(text, parts),
            user_token=user_token,
            stream=False,
        ):
            if event.author == name and event.output is not None:
                final = event.output
    except ValidationError as e:
        # ADK checks the reply against output_schema itself and raises on a mismatch.
        raise AgentOutputError(f"{name} answered in the wrong shape: {e}") from e
    if final is None:
        raise AgentOutputError(f"{name} gave no answer")
    try:
        if isinstance(final, str):
            return output_model.model_validate_json(final)
        return output_model.model_validate(final)
    except (ValidationError, json.JSONDecodeError) as e:
        raise AgentOutputError(f"{name} answered in the wrong shape: {e}") from e


async def run_agent(
    name: str, payload: BaseModel, *, user_id: str = "system", user_token: str = ""
) -> BaseModel:
    """Run one standalone agent on `payload` (its Input model) and return its Output."""
    defn = AGENTS[name]
    if not isinstance(payload, defn.input_model):
        payload = defn.input_model.model_validate(payload)
    if defn.runner:
        return await defn.runner(payload, user_id=user_id, user_token=user_token)
    text = (
        defn.message_text(payload) if defn.message_text else payload.model_dump_json(by_alias=True)
    )
    parts = defn.attachments(payload) if defn.attachments else None
    out = await _call(name, defn.output_model, text, parts, user_id, user_token)
    return defn.check(payload, out) if defn.check else out


async def _run_marking(payload: marking.Input, *, user_id: str, user_token: str) -> marking.Output:
    limit = asyncio.Semaphore(max(1, get_settings().marking_concurrency))

    async def one(answer: marking.AnswerIn) -> marking.Suggestion | None:
        async with limit:
            text = marking.one_input(payload, answer).model_dump_json(by_alias=True)
            try:
                out = await _call("marking", marking.OneOutput, text, None, user_id, user_token)
            except AgentOutputError:
                return None
            return marking.settle(payload, answer, out)

    results = await asyncio.gather(*(one(a) for a in payload.answers))
    return marking.Output(
        suggestions=[r for r in results if r is not None],
        failed=[a.answer_id for a, r in zip(payload.answers, results, strict=True) if r is None],
    )


AGENTS: dict[str, AgentDef] = {
    d.name: d
    for d in [
        _def(variants),
        _def(splitter),
        _def(marking, runner=_run_marking),
        _def(extractor, attachments=extractor.attachment, message_text=extractor.message_text),
        _def(doubt_reply),
        _def(doubt_groups),
        _def(report_narrator),
        _def(notes),
        _def(mistakes),
        _def(attendance),
    ]
}

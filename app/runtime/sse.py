"""Turn ADK events into the reply stream tarklo-server relays to the app.

Events (each is `event: <name>` and one JSON `data:` line), see docs/streaming.md:
  token               {"text"}                 a chunk of the reply, sent as the model writes it
  step                {"text"}                 something the agent did ("Searched the Physics bank")
  card                {"kind", "items"}        the result card
  needs_confirmation  {"actionId", "readBack"} a write waiting for the user's yes
  proposal            {"actionId", "action", "args", "readBack"}  voice only: a write to approve
                      in the chat after the call (tarklo-server saves it as an approval card)
  escalation          {"summary"}              Pilo suggests sending this to the teacher
  done                {"text", "steps", "card", "sources", "escalation"}
  error               {"code", "message"}      code "ai_unavailable" or "internal"
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

from google.adk.events.event import Event
from pydantic import ValidationError

from app.providers.specs import ProviderError

log = logging.getLogger(__name__)

# Friendly step text for tool calls, so the teacher sees what Zuro did without the model
# having to call add_step for every lookup. Tools add entries via register_step_labels.
STEP_LABELS: dict[str, str] = {}

# Tools that take a while (they call models). Their step is sent when the result arrives, so the
# teacher never sees "Built a practice set" ticked while it is still being built.
SLOW_TOOLS: set[str] = set()


def register_step_labels(labels: dict[str, str], *, slow: bool = False) -> None:
    """Add step text for tools. slow=True: the step is sent after the tool returns, and live voice
    tells the client the tool is working while it runs."""
    STEP_LABELS.update(labels)
    if slow:
        SLOW_TOOLS.update(labels)


def slow_calls(event: Event) -> list[str]:
    """The slow tools this event starts, in order."""
    return [c.name for c in event.get_function_calls() if c.name in SLOW_TOOLS]


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _text(event: Event) -> str:
    if not event.content or not event.content.parts:
        return ""
    return "".join(p.text or "" for p in event.content.parts if not getattr(p, "thought", False))


def tool_payloads(event: Event) -> list[tuple[str, dict[str, Any]]]:
    """The step, card and needs_confirmation payloads in one event (shared with live voice)."""
    out: list[tuple[str, dict[str, Any]]] = []
    # A model that calls add_step in the same breath as a slow tool is announcing work that has not
    # happened yet. The tool's own step comes when it returns, so drop the early one.
    early_steps = not slow_calls(event)
    for call in event.get_function_calls():
        args = dict(call.args or {})
        if call.name == "add_step":
            if early_steps and args.get("text"):
                out.append(("step", {"text": str(args["text"])}))
        elif call.name == "show_card":
            out.append(("card", {"kind": args.get("kind"), "items": args.get("items", [])}))
        elif call.name in STEP_LABELS and call.name not in SLOW_TOOLS:
            out.append(("step", {"text": STEP_LABELS[call.name]}))
    for resp in event.get_function_responses():
        body = resp.response if isinstance(resp.response, dict) else {}
        if resp.name in SLOW_TOOLS and body.get("status") == "started":
            # Handed to a background job (app/runtime/background.py): nothing is made yet. The
            # result lands in the chat later, with a bell notification.
            out.append(
                ("step", {"text": str(body.get("step") or "Working on it in the background")})
            )
        elif resp.name in SLOW_TOOLS:
            out.append(("step", {"text": STEP_LABELS[resp.name]}))
            # What a slow tool made (a practice set) goes on screen as soon as it exists, so the
            # teacher can look at it before saying yes, whether or not the model calls show_card.
            card = body.get("card")
            if isinstance(card, dict) and card.get("items"):
                out.append(
                    ("card", {"kind": card.get("kind", "questions"), "items": card["items"]})
                )
        if body.get("status") == "proposed":
            out.append(
                (
                    "proposal",
                    {
                        "actionId": body.get("action_id"),
                        "action": body.get("action"),
                        "args": body.get("args", {}),
                        "readBack": body.get("read_back"),
                    },
                )
            )
        if body.get("status") == "needs_confirmation":
            out.append(
                (
                    "needs_confirmation",
                    {"actionId": body.get("action_id"), "readBack": body.get("read_back")},
                )
            )
    return out


async def reply_stream(
    events: AsyncIterator[Event],
    *,
    speakers: set[str],
    chunk_final: bool = False,
    timeout_s: float | None = None,
    on_done: Callable[[dict[str, Any]], None] | None = None,
) -> AsyncIterator[str]:
    """Yield SSE strings for one reply.

    speakers: authors whose text is the reply (e.g. {"zuro"}); other agents' text stays internal.
    chunk_final: send a speaker's final text as word chunks when it arrives whole
      (models that don't stream, or Pilo's guarded hint).
    timeout_s: give up on the whole reply after this long (REQUEST_TIMEOUT_S).
    """
    text_parts: list[str] = []
    steps: list[str] = []
    card: dict[str, Any] | None = None
    escalation: dict[str, Any] | None = None
    streamed_this_turn = False
    try:
        async for event in _with_deadline(events, timeout_s):
            for name, data in tool_payloads(event):
                if name == "step":
                    steps.append(data["text"])
                elif name == "card":
                    card = data
                yield sse(name, data)
            is_speaker = event.author in speakers
            if is_speaker and isinstance(event.output, dict) and event.output.get("escalate"):
                escalation = {"summary": event.output.get("summary", "")}
                yield sse("escalation", escalation)

            if event.author not in speakers:
                continue
            text = _text(event)
            if not text:
                continue
            if event.partial:
                streamed_this_turn = True
                yield sse("token", {"text": text})
                continue
            # A complete message from a speaker. If it wasn't streamed, send it now.
            if not streamed_this_turn:
                for chunk in _chunks(text) if chunk_final else [text]:
                    yield sse("token", {"text": chunk})
            text_parts.append(text)
            streamed_this_turn = False
    except TimeoutError:
        log.warning("reply took longer than %ss", timeout_s)
        message = "The reply took too long. Please try again."
        yield sse("error", {"code": "ai_unavailable", "message": message})
        return
    except ProviderError as e:
        log.warning("model unavailable: %s", e)
        yield sse("error", {"code": "ai_unavailable", "message": str(e)})
        return
    except ValidationError as e:
        # An agent's output didn't match its schema (ADK raises mid-run): a model failure.
        log.warning("model answered in the wrong shape: %s", e)
        message = "The assistant gave an answer in the wrong format. Please try again."
        yield sse("error", {"code": "ai_unavailable", "message": message})
        return
    except Exception as e:  # noqa: BLE001 - the stream must end with an event the server understands
        log.exception("reply failed")
        code = "ai_unavailable" if _looks_like_model_outage(e) else "internal"
        yield sse("error", {"code": code, "message": "The reply failed. Please try again."})
        return

    done = {
        "text": "\n\n".join(t.strip() for t in text_parts if t.strip()),
        "steps": steps,
        "card": card,
        "sources": [],
        "escalation": escalation,
    }
    if on_done:
        on_done(done)
    yield sse("done", done)


async def _with_deadline(
    events: AsyncIterator[Event], timeout_s: float | None
) -> AsyncIterator[Event]:
    """Pass events through; raise TimeoutError if the whole reply runs past `timeout_s`.

    The deadline applies to waiting for the next event only, never across a `yield`, so a slow
    client can't trigger it and cancellation never lands in the caller's task.
    """
    if not timeout_s:
        async for event in events:
            yield event
        return
    deadline = asyncio.get_running_loop().time() + timeout_s
    iterator = aiter(events)
    try:
        while True:
            try:
                # Scoped to this await in the current task, so ADK's context vars stay intact.
                async with asyncio.timeout_at(deadline):
                    event = await anext(iterator)
            except StopAsyncIteration:
                return
            yield event
    finally:
        aclose = getattr(iterator, "aclose", None)
        if aclose:
            await aclose()


def _chunks(text: str, size: int = 3) -> list[str]:
    words = text.split(" ")
    return [
        " ".join(words[i : i + size]) + (" " if i + size < len(words) else "")
        for i in range(0, len(words), size)
    ]


def _looks_like_model_outage(e: Exception) -> bool:
    name = type(e).__name__.lower()
    return any(k in name for k in ("api", "auth", "ratelimit", "unavailable", "timeout", "connect"))

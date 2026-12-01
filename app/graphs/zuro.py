"""Zuro, the teacher's agent: one supervisor with tools, for text chat and for Live voice.

Tools:
- teacher tools over tarklo-server (app/tools/zuro.py); writes are confirm-gated
- question-bank lookups (app/tools/bank.py)
- the standalone agents (variants, splitter, marking, ...) via run_agent, so their Python
  checks still run and they work the same under Live
- make_practice_set: the practice-set workflow
- add_step / show_card: shape the reply
"""

import inspect
import logging
from datetime import datetime
from functools import cache
from typing import Any
from zoneinfo import ZoneInfo

from google.adk import Agent
from google.adk.tools.function_tool import FunctionTool
from google.adk.tools.tool_context import ToolContext

from app.agents.registry import AGENTS, AgentOutputError, run_agent
from app.graphs.practice import PracticeProposal, PracticeRequest, build_practice_set
from app.prompts import prompt
from app.providers import live_model, text_model
from app.runtime import background, live
from app.runtime.sse import register_step_labels
from app.tools import bank
from app.tools import zuro as teacher
from app.tools.cards import add_step, show_card
from app.tools.server import USER_TOKEN

TEXT_NAME = "zuro"
LIVE_NAME = "zuro_live"
IST = ZoneInfo("Asia/Kolkata")
log = logging.getLogger(__name__)

# Agents Zuro can call. The extractor needs an uploaded file, so it's used from the API only.
AGENT_TOOLS = (
    "variants",
    "splitter",
    "marking",
    "doubt_reply",
    "doubt_groups",
    "report_narrator",
    "notes",
    "mistakes",
    "attendance",
)

register_step_labels(bank.STEP_LABELS)
register_step_labels(
    {
        "variants": "Made question variants",
        "splitter": "Split the question into parts",
        "marking": "Suggested marks",
        "doubt_reply": "Drafted a reply",
        "doubt_groups": "Read why students are stuck",
        "report_narrator": "Summarised the report",
        "notes": "Drafted a note",
        "mistakes": "Looked at where marks went",
        "attendance": "Matched names to the class list",
        "make_practice_set": "Built a practice set",
    },
    slow=True,
)


def _user_id(tool_context: ToolContext) -> str:
    return getattr(tool_context, "user_id", None) or "teacher"


def agent_tool(name: str) -> FunctionTool:
    """A typed tool that runs one standalone agent on a request of its Input model."""
    defn = AGENTS[name]

    async def tool(request: Any, tool_context: ToolContext) -> Any:
        try:
            out = await run_agent(
                name,
                request,
                user_id=_user_id(tool_context),
                user_token=tool_context.state.get(USER_TOKEN, ""),
            )
        except AgentOutputError as e:
            return {"error": str(e)}
        return out.model_dump(by_alias=True, mode="json")

    tool.__name__ = name
    tool.__doc__ = defn.description
    tool.__signature__ = inspect.Signature(
        [
            inspect.Parameter(
                "request", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=defn.input_model
            ),
            inspect.Parameter(
                "tool_context", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=ToolContext
            ),
        ]
    )
    tool.__annotations__ = {"request": defn.input_model, "tool_context": ToolContext}
    return FunctionTool(tool)


PRACTICE_STEP = "Building a practice set in the background"


async def make_practice_set(request: PracticeRequest, tool_context: ToolContext) -> Any:
    """Build a practice set (picked from the banks, checked, balanced) for weak topics.

    It takes about a minute, so it runs in the background and returns status "started" at
    once. Tell the teacher in one line that it is being built, that it will appear in this chat
    and they will get a notification in the bell when it is ready, and that they don't need to
    wait. Do not call show_card or add_step for it. Nothing is saved as an assignment: create
    one only when the teacher later asks to assign the set.
    """
    if isinstance(request, dict):
        request = PracticeRequest.model_validate(request)
    user_id = _user_id(tool_context)
    token = tool_context.state.get(USER_TOKEN, "")
    chat_id = tool_context.state.get(background.CHAT_ID)
    if not chat_id:
        # No stored chat to deliver to: build it now and hand it back.
        proposal = await build_practice_set(request, user_id=user_id, user_token=token)
        return proposal.model_dump(by_alias=True, mode="json")
    background.spawn(
        practice_job(request, chat_id=str(chat_id), user_id=user_id, user_token=token),
        name=f"practice:{chat_id}",
    )
    return {
        "status": "started",
        "step": PRACTICE_STEP,
        "topic": request.topic,
        "note": "Running in the background. The set will appear in this chat and the teacher "
        "gets a bell notification when it is ready, usually within a minute.",
    }


async def practice_job(
    request: PracticeRequest, *, chat_id: str, user_id: str, user_token: str
) -> None:
    """Build the set, then save it into the chat and notify the teacher, success or not."""
    topic = request.topic.strip() or "your topic"
    try:
        try:
            proposal = await build_practice_set(request, user_id=user_id, user_token=user_token)
        except Exception as e:  # noqa: BLE001
            if not rate_limited(e):
                raise
            # The model's per-minute quota ran out mid-build: wait for it to reset, then once more.
            log.warning(
                "practice set for chat %s hit the rate limit; retrying in a minute", chat_id
            )
            await background.pause(QUOTA_WAIT_S)
            proposal = await build_practice_set(request, user_id=user_id, user_token=user_token)
    except Exception as e:  # noqa: BLE001 - the teacher must hear about any failure
        log.exception("practice set for chat %s failed", chat_id)
        reason = str(e) if isinstance(e, AgentOutputError) else "something went wrong"
        await background.post_result(
            chat_id=chat_id,
            user_id=user_id,
            text=f"I couldn't build the practice set on {topic}: {reason}. Ask me to try again.",
            title=f"Practice set on {topic} didn't finish",
            body="Open the chat to try again.",
        )
        live.announce(
            f"zuro:{chat_id}",
            f"The practice set on {topic} couldn't be built. Tell the teacher in one short "
            "sentence, and that they can ask you to try again.",
        )
        return
    await background.post_result(
        chat_id=chat_id,
        user_id=user_id,
        text=practice_text(proposal),
        steps=["Built a practice set"],
        card=proposal.card.model_dump(by_alias=True, mode="json") if proposal.card.items else None,
        title=f"Practice set ready: {proposal.topic or topic}",
        body=practice_body(proposal),
    )
    n = len(proposal.questions)
    live.announce(
        f"zuro:{chat_id}",
        f"The practice set on {proposal.topic or topic} is ready: {n} question"
        f"{'s' if n != 1 else ''}, saved in this chat. Tell the teacher in one short sentence, "
        "and that they can look at it and assign it after the call. Don't read the questions.",
    )


QUOTA_WAIT_S = 60


def rate_limited(e: BaseException) -> bool:
    """Whether e (or what caused it) is the model saying "too many requests" (429)."""
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if getattr(e, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(e):
            return True
        e = e.__cause__ or e.__context__
    return False


def practice_text(p: PracticeProposal) -> str:
    """The chat message for a finished set. It names the bank question ids, because later turns
    only see the chat's text and need them to create the assignment."""
    n = len(p.questions)
    if n == 0:
        lines = [f"I couldn't find questions for a practice set on {p.topic}."]
        lines += p.warnings
        return " ".join(lines)
    lines = [f"Your practice set on {p.topic} is ready: {n} question{'s' if n != 1 else ''}."]
    if p.summary:
        lines.append(p.summary)
    lines += p.warnings
    banked = [f"#{q.bank_question_id} ({q.type})" for q in p.questions if q.bank_question_id]
    if banked:
        lines.append("From your banks: " + ", ".join(banked) + ".")
    lines.append("Ask me to assign it and say which class.")
    return " ".join(lines)


def practice_body(p: PracticeProposal) -> str:
    n = len(p.questions)
    if n == 0:
        return "No questions matched. Open the chat for details."
    return f"{n} question{'s' if n != 1 else ''}, ready to review and assign."


def tools() -> list[Any]:
    return [
        *teacher.TOOLS,
        bank.search_questions,
        bank.list_banks,
        bank.get_question,
        *(agent_tool(n) for n in AGENT_TOOLS if n in AGENTS),
        make_practice_set,
        add_step,
        show_card,
    ]


@cache
def zuro_agent() -> Agent:
    """Zuro for text chat."""
    return Agent(
        name=TEXT_NAME,
        model=text_model("zuro"),
        instruction=prompt("zuro/supervisor"),
        description="Zuro, the teacher's assistant.",
        tools=tools(),
    )


@cache
def zuro_live_agent() -> Agent:
    """Zuro on Gemini Live: same tools, plus the speaking rules."""
    return Agent(
        name=LIVE_NAME,
        model=live_model(),
        instruction=prompt("zuro/supervisor") + "\n" + prompt("zuro/voice"),
        description="Zuro, the teacher's assistant, by voice.",
        tools=tools(),
    )


def reset_cache() -> None:
    zuro_agent.cache_clear()
    zuro_live_agent.cache_clear()


def chat_state(context: list[dict[str, Any]] | None, chat_id: str = "") -> dict[str, Any]:
    """Session state: today's date and the attached context chips (the supervisor prompt reads
    them), and the chat id, where background work delivers its result."""
    chips = context or []
    rendered = "; ".join(f"{c.get('kind')} {c.get('label')} (id {c.get('id')})" for c in chips)
    state = {
        "today": datetime.now(IST).strftime("%A %d %B %Y, %H:%M IST"),
        "chat_context": rendered or "nothing",
    }
    if chat_id:
        state[background.CHAT_ID] = chat_id
    return state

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
from datetime import datetime
from functools import cache
from typing import Any
from zoneinfo import ZoneInfo

from google.adk import Agent
from google.adk.tools.function_tool import FunctionTool
from google.adk.tools.tool_context import ToolContext

from app.agents.registry import AGENTS, AgentOutputError, run_agent
from app.graphs.practice import PracticeRequest, build_practice_set
from app.prompts import prompt
from app.providers import live_model, text_model
from app.runtime.sse import register_step_labels
from app.tools import bank
from app.tools import zuro as teacher
from app.tools.cards import add_step, show_card
from app.tools.server import USER_TOKEN

TEXT_NAME = "zuro"
LIVE_NAME = "zuro_live"
IST = ZoneInfo("Asia/Kolkata")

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


async def make_practice_set(request: PracticeRequest, tool_context: ToolContext) -> Any:
    """Build a practice set (picked from the banks, checked, balanced) for weak topics.

    Nothing is saved: show the questions with show_card and create the assignment only after
    the teacher agrees.
    """
    if isinstance(request, dict):
        request = PracticeRequest.model_validate(request)
    proposal = await build_practice_set(
        request,
        user_id=_user_id(tool_context),
        user_token=tool_context.state.get(USER_TOKEN, ""),
    )
    return proposal.model_dump(by_alias=True, mode="json")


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


def chat_state(context: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Session state the supervisor prompt reads: today's date and the attached context chips."""
    chips = context or []
    rendered = "; ".join(f"{c.get('kind')} {c.get('label')} (id {c.get('id')})" for c in chips)
    return {
        "today": datetime.now(IST).strftime("%A %d %B %Y, %H:%M IST"),
        "chat_context": rendered or "nothing",
    }

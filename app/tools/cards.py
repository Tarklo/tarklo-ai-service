"""Tools that shape Zuro's reply: the steps list ("How Zuro did it") and the result card.

The runtime streams each call as a `step` or `card` event the moment the model makes it.
"""

from typing import Any, Literal

from google.adk.tools.tool_context import ToolContext

STEPS = "_steps"
CARD = "_card"
SOURCES = "_sources"


def add_step(text: str, tool_context: ToolContext) -> dict:
    """Tell the teacher one thing you just did, in a few words (e.g. "Searched the Physics bank").

    Args:
      text: the step, under 60 characters, past tense.
    """
    steps = list(tool_context.state.get(STEPS, []))
    steps.append(text)
    tool_context.state[STEPS] = steps
    return {"ok": True}


def show_card(
    kind: Literal["questions", "students", "plan"],
    items: list[dict[str, Any]],
    tool_context: ToolContext,
) -> dict:
    """Show a result card under your reply. Use at most once per reply.

    Args:
      kind: "questions", "students" or "plan".
      items: for questions {number, text, points, difficulty: easy|medium|hard, type};
        for students {student: {id, name}, classId, lines: [string]};
        for plan {time: "0–5", text}.
    """
    tool_context.state[CARD] = {"kind": kind, "items": items}
    return {"ok": True}

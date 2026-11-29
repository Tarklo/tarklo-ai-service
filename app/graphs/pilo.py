"""Pilo, the student's study helper, as a workflow.

START → intake → context → tutor → guard → check ─LEAK→ tutor (at most 2 retries)
                                                └─OK──→ escalation → finish

- intake (LLM) restates what the student asked, reading any photo of their working.
- context (code) fetches the question, their saved answer, the key and materials.
- tutor (LLM) writes one hint; guard (LLM) checks it doesn't give the answer away.
- check (code) loops back to the tutor with feedback, or after 2 retries uses a safe hint.
- escalation (LLM) decides whether to offer sending the doubt to the teacher.
- finish (code) emits the approved hint as the reply. Only `finish` speaks to the student,
  so a leaked hint never reaches them.
"""

import json
from functools import cache
from typing import Literal

from google.adk import Agent, Context, Event, Workflow
from pydantic import BaseModel, Field

from app.prompts import prompt
from app.providers import text_model
from app.tools.pilo import question_context

MAX_RETRIES = 2
# Function nodes speak as the workflow, and only `finish` emits text.
SPEAKER = "pilo"

# Session-state keys the prompts read (declared in their headers).
ASK = "pilo_ask"
QUESTION = "pilo_question"
STUDENT_ANSWER = "pilo_student_answer"
ANSWER_KEY = "pilo_answer_key"
MATERIALS = "pilo_materials"
HINT = "pilo_hint"
TRIES = "_pilo_tries"
LANGUAGE = "_pilo_language"
INTAKE = "_pilo_intake"
# Set by the router from the request.
HISTORY = "pilo_history"
ASSIGNMENT_ID = "_pilo_assignment_id"
QUESTION_ID = "_pilo_question_id"

FALLBACK_HINT = {
    "en": (
        "Let's take it one step at a time. Read the question again and write down what is given "
        "and what you need to find. Which rule or formula from this chapter links them? "
        "Try that first step and tell me what you get."
    ),
    "hi": (
        "चलो एक-एक कदम चलते हैं। सवाल फिर से पढ़ो और लिखो कि क्या दिया है और क्या निकालना है। "
        "इस chapter का कौन सा rule या formula इन्हें जोड़ता है? पहला step करके बताओ।"
    ),
    "hinglish": (
        "Chalo ek-ek step karte hain. Question dobara padho aur likho kya diya hai aur kya "
        "nikalna hai. Is chapter ka kaunsa rule ya formula inhe jodta hai? Pehla step karke batao."
    ),
}


class PiloIntake(BaseModel):
    ask: str = Field(description="What the student wants, in one plain sentence")
    working_seen: str = Field("", description="What their photo of working shows, or ''")
    language: Literal["en", "hi", "hinglish"] = "en"
    wants_teacher: bool = False
    upset: bool = False


class PiloGuardVerdict(BaseModel):
    leaks: bool
    reason: str = ""


class PiloEscalation(BaseModel):
    send_to_teacher: bool = False
    summary: str = ""


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, default=str)


async def gather_context(node_input: PiloIntake, ctx: Context) -> str:
    """Fetch what the tutor needs, store it for the prompts, and brief the tutor."""
    found = await question_context(
        ctx.state, ctx.state.get(ASSIGNMENT_ID), ctx.state.get(QUESTION_ID)
    )
    ask = node_input.ask
    if node_input.working_seen:
        ask += f" Their working shows: {node_input.working_seen}"
    ctx.state[ASK] = ask
    ctx.state[QUESTION] = found["question"] or "(not given)"
    ctx.state[STUDENT_ANSWER] = found["student_answer"] or "(nothing saved yet)"
    ctx.state[ANSWER_KEY] = _text(found["answer_key"]) or "(not available)"
    ctx.state[MATERIALS] = ", ".join(found["materials"]) or "(none)"
    ctx.state[LANGUAGE] = node_input.language
    ctx.state[INTAKE] = node_input.model_dump()
    ctx.state[TRIES] = 0
    return (
        f"Write a hint for this student. They ask: {ask} Reply in language: {node_input.language}."
    )


def check(node_input: PiloGuardVerdict, ctx: Context) -> Event:
    """Loop back to the tutor if the hint leaks; after MAX_RETRIES use a safe hint."""
    if not node_input.leaks:
        return Event(route="OK", output=ctx.state.get(HINT, ""))
    tries = int(ctx.state.get(TRIES, 0)) + 1
    if tries > MAX_RETRIES:
        safe = FALLBACK_HINT.get(ctx.state.get(LANGUAGE, "en"), FALLBACK_HINT["en"])
        return Event(route="OK", output=safe, state={TRIES: tries, HINT: safe})
    feedback = (
        f"Your last hint gave too much away ({node_input.reason}). "
        "Write a new, vaguer hint that points at the next step only."
    )
    return Event(route="LEAK", output=feedback, state={TRIES: tries})


def finish(node_input: PiloEscalation, ctx: Context) -> Event:
    """Send the approved hint to the student, with the escalation decision."""
    intake = ctx.state.get(INTAKE) or {}
    escalate = node_input.send_to_teacher or bool(
        intake.get("wants_teacher") or intake.get("upset")
    )
    summary = node_input.summary or (ctx.state.get(ASK, "") if escalate else "")
    return Event(
        message=ctx.state.get(HINT, ""),
        output={"escalate": escalate, "summary": summary},
    )


def pilo_workflow() -> Workflow:
    intake = Agent(
        name="intake",
        model=text_model("pilo_intake"),
        instruction=prompt("pilo/intake"),
        output_schema=PiloIntake,
        mode="single_turn",
    )
    tutor = Agent(
        name="tutor",
        model=text_model("pilo_tutor"),
        instruction=prompt("pilo/tutor"),
        output_key=HINT,
        mode="single_turn",
    )
    guard = Agent(
        name="guard",
        model=text_model("pilo_guard"),
        instruction=prompt("pilo/guard"),
        output_schema=PiloGuardVerdict,
        mode="single_turn",
    )
    escalation = Agent(
        name="escalation",
        model=text_model("pilo_escalation"),
        instruction=prompt("pilo/escalation"),
        output_schema=PiloEscalation,
        mode="single_turn",
    )
    return Workflow(
        name="pilo",
        edges=[
            ("START", intake, gather_context, tutor, guard, check),
            (check, {"LEAK": tutor, "OK": escalation}),
            (escalation, finish),
        ],
    )


@cache
def pilo_workflow_cached() -> Workflow:
    """The workflow built once per process (tests call pilo_workflow_cached.cache_clear())."""
    return pilo_workflow()

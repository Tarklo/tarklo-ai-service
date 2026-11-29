"""Practice-set builder: a graph of agents that plans, drafts, checks and reviews a set.

    START → planner → retrieve_questions → generator → verifier → check_route
    check_route ─FIX→ generator   (at most MAX_FIXES times)
    check_route ─OK──→ reviewer → assemble_set

The result is a proposal: nothing is saved until the teacher confirms it. Numeric answers on
new questions are re-computed in Python; a question whose answer still doesn't check out after
the last fix is dropped, never returned.
"""

from functools import cache
from typing import Any, Literal

from google.adk import Agent, Context, Event, Workflow
from pydantic import Field, ValidationError

from app.agents.common import Difficulty, Model, QuestionType
from app.agents.registry import AgentOutputError
from app.agents.variants import close_enough, first_number
from app.prompts import prompt
from app.providers import text_model
from app.runtime.runner import run, user_content
from app.tools import bank
from app.tools.math import MathError, compute, safe_eval

MAX_FIXES = 2
MAX_CANDIDATES = 20

# Session state keys
REQUEST = "practice_request"
PLAN = "practice_plan"
MATERIAL = "practice_material"
DRAFT = "practice_draft"
REVIEW = "practice_review"
TRIES = "practice_tries"
WARNINGS = "practice_warnings"
BAD = "practice_bad_numbers"


# ---------- API models ----------


class PracticeRequest(Model):
    topic: str = Field(description="What to practise, e.g. 'sign convention in lens formula'")
    count: int = Field(5, ge=1, le=20)
    difficulty: Literal["easy", "medium", "hard", "mixed"] = "mixed"
    types: list[QuestionType] = Field(
        default_factory=list, description="Allowed types; empty = any"
    )
    bank_ids: list[int] = Field(default_factory=list, description="Banks to search; empty = all")
    class_id: str = ""
    student_ids: list[str] = Field(default_factory=list, description="Who the set is for, if known")
    context: str = Field(
        "", description="Why: a doubt-group summary, weak marking points from a report, etc."
    )


class PracticeQuestion(Model):
    number: int
    source: Literal["bank", "new"]
    bank_question_id: int | None = Field(None, description="Set when taken from a bank")
    type: QuestionType
    text: str
    points: float = Field(1, ge=0)
    difficulty: Difficulty = "medium"
    options: list[str] = Field(default_factory=list)
    answer_index: int | None = None
    answer_indices: list[int] = Field(default_factory=list)
    answer: str = ""
    ideal_answer: str = ""
    marking_points: list[str] = Field(default_factory=list)
    formula: str = Field("", description="New numeric questions: the expression giving the answer")
    values: dict[str, float] = Field(default_factory=dict, description="Values used in `formula`")


class CardItem(Model):
    number: int
    text: str
    points: float
    difficulty: Difficulty
    type: QuestionType


class QuestionsCard(Model):
    kind: Literal["questions"] = "questions"
    items: list[CardItem] = Field(default_factory=list)


class PracticeProposal(Model):
    topic: str
    summary: str = ""
    questions: list[PracticeQuestion] = Field(default_factory=list)
    card: QuestionsCard = Field(default_factory=QuestionsCard)
    warnings: list[str] = Field(default_factory=list)


# ---------- What the agents return ----------


class Plan(Model):
    topic: str
    search_terms: list[str] = Field(default_factory=list, description="1 to 4 short bank searches")
    count: int = Field(5, ge=1, le=20)
    easy: int = Field(0, ge=0)
    medium: int = Field(0, ge=0)
    hard: int = Field(0, ge=0)
    types: list[QuestionType] = Field(default_factory=list)
    focus: str = Field("", description="The exact skill or step the set must practise")


class Draft(Model):
    questions: list[PracticeQuestion] = Field(default_factory=list)
    note: str = ""


class Issue(Model):
    number: int
    problem: str
    fix: str = ""


class Verification(Model):
    ok: bool
    issues: list[Issue] = Field(default_factory=list)


class Dropped(Model):
    number: int
    reason: str


class Review(Model):
    keep: list[int] = Field(default_factory=list, description="Question numbers to keep, in order")
    dropped: list[Dropped] = Field(default_factory=list)
    summary: str = Field("", description="One sentence for the teacher about the set")


# ---------- Function nodes ----------


async def retrieve_questions(node_input: Plan, ctx: Context) -> dict[str, Any]:
    """Search the teacher's banks with the planner's terms."""
    request = PracticeRequest.model_validate(ctx.state.get(REQUEST) or {"topic": node_input.topic})
    banks: list[int | None] = list(request.bank_ids) or [None]
    terms = node_input.search_terms[:4] or [node_input.topic]
    found: dict[int, dict[str, Any]] = {}
    warnings: list[str] = []
    for term in terms:
        for bank_id in banks:
            result = await bank.search(ctx.state, q=term, bank_id=bank_id)
            if isinstance(result, dict):
                warnings.append(f"Couldn't search the banks: {result.get('error')}")
                break
            for q in result:
                if not node_input.types or q.get("type") in node_input.types:
                    found.setdefault(q["id"], q)
    material = {
        "request": request.model_dump(by_alias=True),
        "plan": node_input.model_dump(by_alias=True),
        "candidates": list(found.values())[:MAX_CANDIDATES],
    }
    ctx.state[MATERIAL] = material
    if warnings:
        ctx.state[WARNINGS] = sorted(set(warnings))
    return material


def numeric_issues(draft: Draft) -> list[Issue]:
    """Re-compute every new numeric answer from its formula and values."""
    issues: list[Issue] = []
    for q in draft.questions:
        if q.source != "new" or q.type not in ("nat", "mcq"):
            continue
        if not q.formula:
            if q.type == "nat":
                issues.append(
                    Issue(number=q.number, problem="No formula given to check the answer")
                )
            continue
        try:
            expected = safe_eval(q.formula, q.values)
        except MathError as e:
            issues.append(Issue(number=q.number, problem=f"Formula can't be worked out: {e}"))
            continue
        stated_text = (
            q.options[q.answer_index]
            if q.type == "mcq"
            and q.answer_index is not None
            and 0 <= q.answer_index < len(q.options)
            else q.answer
        )
        stated = first_number(stated_text)
        matches = stated is not None and (
            close_enough(stated, expected, None) or close_enough(stated, expected, 2)
        )
        if not matches:
            issues.append(
                Issue(
                    number=q.number,
                    problem=f"Answer {stated_text!r} doesn't match the formula ({expected:g})",
                    fix=f"Use {expected:g}",
                )
            )
    return issues


def check_route(node_input: Verification, ctx: Context) -> Event:
    """Send the draft back to the generator with the issues, or on to the reviewer."""
    draft = Draft.model_validate(ctx.state.get(DRAFT) or {})
    computed = numeric_issues(draft)
    issues = [*node_input.issues, *computed]
    tries = int(ctx.state.get(TRIES, 0))
    if issues and tries < MAX_FIXES:
        ctx.state[TRIES] = tries + 1
        material = ctx.state.get(MATERIAL) or {}
        return Event(
            output={
                **material,
                "previousDraft": draft.model_dump(by_alias=True),
                "issues": [i.model_dump(by_alias=True) for i in issues],
            },
            route="FIX",
        )
    ctx.state[BAD] = sorted({i.number for i in computed})
    if issues:
        ctx.state[WARNINGS] = [
            *ctx.state.get(WARNINGS, []),
            *(f"Q{i.number}: {i.problem}" for i in node_input.issues),
        ]
    return Event(
        output={
            "request": (ctx.state.get(MATERIAL) or {}).get("request"),
            "draft": draft.model_dump(by_alias=True),
            "unresolvedIssues": [i.model_dump(by_alias=True) for i in issues],
        },
        route="OK",
    )


def assemble_set(node_input: Review, ctx: Context) -> Event:
    """Order, number and cap the questions; build the card for the reply."""
    request = PracticeRequest.model_validate(ctx.state.get(REQUEST) or {"topic": ""})
    draft = Draft.model_validate(ctx.state.get(DRAFT) or {})
    bad = set(ctx.state.get(BAD, []))
    by_number = {q.number: q for q in draft.questions}
    order = [n for n in node_input.keep if n in by_number] or list(by_number)
    warnings = list(ctx.state.get(WARNINGS, []))
    dropped_bad = [n for n in order if n in bad]
    if dropped_bad:
        warnings.append(
            f"Dropped {len(dropped_bad)} question(s) whose answers didn't check out: "
            + ", ".join(f"Q{n}" for n in dropped_bad)
        )
    kept = [by_number[n] for n in order if n not in bad][: request.count]
    questions = [q.model_copy(update={"number": i}) for i, q in enumerate(kept, 1)]
    card = QuestionsCard(
        items=[
            CardItem(
                number=q.number, text=q.text, points=q.points, difficulty=q.difficulty, type=q.type
            )
            for q in questions
        ]
    )
    proposal = PracticeProposal(
        topic=request.topic,
        summary=node_input.summary,
        questions=questions,
        card=card,
        warnings=warnings,
    )
    return Event(output=proposal.model_dump(by_alias=True))


# ---------- The graph ----------


@cache
def practice_workflow() -> Workflow:
    planner = Agent(
        name="practice_planner",
        model=text_model("practice_planner"),
        instruction=prompt("practice/planner"),
        description="Plans a practice set: focus, difficulty mix, bank searches.",
        output_schema=Plan,
        output_key=PLAN,
    )
    generator = Agent(
        name="practice_generator",
        model=text_model("practice_generator"),
        instruction=prompt("practice/generator"),
        description="Picks bank questions and writes new ones to fill the plan.",
        output_schema=Draft,
        output_key=DRAFT,
        tools=[compute],
    )
    verifier = Agent(
        name="practice_verifier",
        model=text_model("practice_verifier"),
        instruction=prompt("practice/verifier"),
        description="Solves every question and flags wrong answers or unclear wording.",
        output_schema=Verification,
        tools=[compute],
    )
    reviewer = Agent(
        name="practice_reviewer",
        model=text_model("practice_reviewer"),
        instruction=prompt("practice/reviewer"),
        description="Checks the set's difficulty and coverage, orders it, drops weak questions.",
        output_schema=Review,
        output_key=REVIEW,
    )
    return Workflow(
        name="practice",
        edges=[
            ("START", planner, retrieve_questions, generator, verifier, check_route),
            (check_route, {"FIX": generator, "OK": reviewer}),
            (reviewer, assemble_set),
        ],
    )


def reset_cache() -> None:
    practice_workflow.cache_clear()


async def build_practice_set(
    req: PracticeRequest, *, user_id: str, user_token: str
) -> PracticeProposal:
    """Run the practice graph once and return its proposal."""
    final: Any = None
    try:
        async for event in run(
            practice_workflow(),
            user_id=user_id,
            message=user_content(req.model_dump_json(by_alias=True)),
            state={REQUEST: req.model_dump(by_alias=True)},
            user_token=user_token,
            stream=False,
        ):
            if isinstance(event.output, dict) and "card" in event.output:
                final = event.output
    except ValidationError as e:
        raise AgentOutputError(f"a practice agent answered in the wrong shape: {e}") from e
    if final is None:
        raise AgentOutputError("the practice set builder gave no result")
    return PracticeProposal.model_validate(final)

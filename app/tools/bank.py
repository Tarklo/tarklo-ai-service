"""Question-bank tools over tarklo-server, as the signed-in teacher.

`search` and `trim` are plain helpers (the practice workflow uses them); `search_questions`,
`list_banks` and `get_question` are model tools (Zuro uses them).
"""

from typing import Any, Literal

from google.adk.tools.tool_context import ToolContext

from app.tools.server import call

QuestionType = Literal[
    "mcq", "msq", "nat", "subjective", "fill_blank", "match", "ordering", "group"
]
# Path segment for each type's own endpoint, e.g. GET /fill-blank/{id}.
TYPE_PATHS = {
    "mcq": "mcq",
    "msq": "msq",
    "nat": "nat",
    "subjective": "subjective",
    "fill_blank": "fill-blank",
    "match": "match",
    "ordering": "ordering",
    "group": "groups",
}
_KEEP = (
    "id",
    "type",
    "bankId",
    "bankName",
    "text",
    "points",
    "difficulty",
    "tags",
    "options",
    "answerIndex",
    "answerIndices",
    "answer",
    "idealAnswer",
    "criteria",
    "hasVariables",
)


def trim(question: dict[str, Any]) -> dict[str, Any]:
    """The fields a model needs, without empty ones."""
    return {k: question[k] for k in _KEEP if question.get(k) not in (None, "", [], {})}


async def search(
    state: Any,
    q: str | None = None,
    bank_id: int | None = None,
    type: str | None = None,
    difficulty: str | None = None,
    limit: int = 15,
) -> list[dict[str, Any]] | dict[str, Any]:
    """Questions from the caller's banks matching the filters, trimmed; or {"error": ...}."""
    params = {"q": q, "bankId": bank_id, "type": type, "difficulty": difficulty}
    found = await call(state, "GET", "/questions", params=params)
    if isinstance(found, dict) and "error" in found:
        return found
    return [trim(x) for x in (found or [])[:limit]]


async def search_questions(
    tool_context: ToolContext,
    query: str = "",
    bank_id: int | None = None,
    type: QuestionType | None = None,
    difficulty: Literal["easy", "medium", "hard"] | None = None,
) -> dict:
    """Search the teacher's question banks.

    Args:
      query: words that appear in the question text, e.g. "refraction" or "quadratic". Empty
        lists the most recent questions.
      bank_id: only this bank (from list_banks).
      type: only this question type.
      difficulty: only this difficulty.

    Returns:
      {"questions": [...]} with id, type, text, points, difficulty, options and answer fields,
      or {"error": reason}.
    """
    found = await search(tool_context.state, query or None, bank_id, type, difficulty)
    return found if isinstance(found, dict) else {"questions": found}


async def list_banks(tool_context: ToolContext) -> dict:
    """List the teacher's question banks.

    Returns:
      {"banks": [...]} with each bank's id, name and subject, or {"error": reason}.
    """
    banks = await call(tool_context.state, "GET", "/banks")
    return banks if isinstance(banks, dict) else {"banks": banks or []}


async def get_question(tool_context: ToolContext, type: QuestionType, question_id: int) -> dict:
    """Read one question in full.

    Args:
      type: the question's type, as search_questions returned it.
      question_id: its id.
    """
    return await call(tool_context.state, "GET", f"/{TYPE_PATHS[type]}/{question_id}")


STEP_LABELS = {
    "search_questions": "Searched your question banks",
    "list_banks": "Looked at your banks",
    "get_question": "Opened a question",
}

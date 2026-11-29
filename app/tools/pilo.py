"""Read-only lookups for Pilo, as the signed-in student.

Pilo's context node calls these directly (not the model). Missing ids or a failed call give
an empty context rather than an error: Pilo can still help from the student's message.
"""

from typing import Any

from app.tools.server import call


def _answer_text(draft: dict | None) -> str:
    if not draft:
        return ""
    resp = draft.get("response")
    if resp in (None, "", [], {}):
        return ""
    return resp if isinstance(resp, str) else str(resp)


async def question_context(
    state: Any, assignment_id: int | None, question_id: int | None
) -> dict[str, Any]:
    """The question the student is on, their saved answer, the key (if any) and class materials."""
    ctx: dict[str, Any] = {
        "question": "",
        "student_answer": "",
        "answer_key": "",
        "materials": [],
        "pilo_hints_allowed": True,
    }
    if not assignment_id:
        return ctx
    detail = await call(state, "GET", f"/me/assignments/{assignment_id}")
    if not isinstance(detail, dict) or "error" in detail:
        return ctx
    ctx["pilo_hints_allowed"] = bool(detail.get("piloHints", True))
    questions = detail.get("questions") or []
    q = next((x for x in questions if x.get("id") == question_id), None)
    if q is None and len(questions) == 1:
        q = questions[0]
    if q:
        parts = [q.get("stimulus") or "", q.get("text") or ""]
        options = q.get("options") or []
        if options:
            labels = [o.get("text", "") if isinstance(o, dict) else str(o) for o in options]
            parts.append("Options: " + " | ".join(labels))
        ctx["question"] = "\n".join(p for p in parts if p).strip()
        ctx["student_answer"] = _answer_text(q.get("draft"))
        key = next(
            (k for k in detail.get("answerKey") or [] if k.get("questionId") == q.get("id")),
            None,
        )
        if key:
            ctx["answer_key"] = {
                k: v for k, v in key.items() if k != "questionId" and v not in (None, [], "")
            }
    class_id = detail.get("classId")
    if class_id:
        mats = await call(state, "GET", f"/classes/{class_id}/materials")
        if isinstance(mats, list):
            ctx["materials"] = [m.get("title", "") for m in mats[:10]]
    return ctx

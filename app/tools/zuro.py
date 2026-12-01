"""Zuro's teacher tools: read the class's real data and, after a read-back, change it.

Question-bank lookups are in app/tools/bank.py.

Every call goes to tarklo-server's public API as the signed-in teacher (app.tools.server), so
the server's own ownership checks apply. Writes go through app.tools.confirm.gate: the first
call returns a read-back, and only a second call with confirmed=true and the same arguments
runs it.
"""

from types import SimpleNamespace
from typing import Any, Literal

from google.adk.tools.tool_context import ToolContext

from app.runtime.sse import register_step_labels
from app.tools.confirm import gate
from app.tools.server import USER_TOKEN, call

ItemType = Literal["mcq", "msq", "nat", "subjective", "fill_blank", "match", "ordering", "group"]
AttendanceStatus = Literal["present", "late", "absent"]
AssignmentKind = Literal["practice", "worksheet", "test", "quiz", "practice_set"]


# --- Reads -------------------------------------------------------------------------------


async def list_classes(tool_context: ToolContext) -> Any:
    """List the classes this teacher teaches, with ids, names, subjects and student counts."""
    data = await call(tool_context.state, "GET", "/classes")
    if isinstance(data, list):
        return [
            {
                "id": c.get("id"),
                "name": c.get("name"),
                "subject": c.get("subject"),
                "studentCount": c.get("studentCount"),
                "toMarkCount": c.get("toMarkCount"),
            }
            for c in data
        ]
    return data


async def class_roster(class_id: int, tool_context: ToolContext) -> Any:
    """List the students in a class: id, name, roll number, average and recent trend.

    Args:
      class_id: the class id from list_classes.
    """
    data = await call(tool_context.state, "GET", f"/classes/{class_id}/students")
    if isinstance(data, list):
        return [
            {
                "id": (s.get("student") or {}).get("id"),
                "name": (s.get("student") or {}).get("name"),
                "rollNo": s.get("rollNo"),
                "average": s.get("average"),
                "trend": s.get("trend"),
                "flags": s.get("flags"),
            }
            for s in data
        ]
    return data


async def class_assignments(class_id: int, tool_context: ToolContext) -> Any:
    """List a class's assignments with status, due date and hand-in counts.

    Args:
      class_id: the class id.
    """
    data = await call(tool_context.state, "GET", f"/classes/{class_id}/assignments")
    if isinstance(data, list):
        keys = (
            "id",
            "title",
            "kind",
            "status",
            "dueAt",
            "questionCount",
            "points",
            "studentCount",
            "handedIn",
            "late",
            "missing",
            "toMark",
            "released",
        )
        return [{k: a.get(k) for k in keys} for a in data]
    return data


async def report_overview(
    tool_context: ToolContext, class_id: int | None = None, weeks: int | None = None
) -> Any:
    """How a class (or all the teacher's classes) is doing: averages, chapters, watchlist.

    Args:
      class_id: one class, or leave empty for all.
      weeks: how many recent weeks to cover.
    """
    params = {"classId": class_id, "weeks": weeks}
    return await call(tool_context.state, "GET", "/reports/overview", params=params)


async def student_report(
    student_id: str, tool_context: ToolContext, class_id: int | None = None
) -> Any:
    """One student's progress: marks over time, chapters, missing work.

    Args:
      student_id: the student's id from class_roster.
      class_id: limit to one class.
    """
    params = {"classId": class_id}
    return await call(tool_context.state, "GET", f"/reports/students/{student_id}", params=params)


async def list_doubt_groups(tool_context: ToolContext, class_id: int | None = None) -> Any:
    """Open student doubts, grouped by class and assignment question.

    Args:
      class_id: only this class.
    """
    return await call(tool_context.state, "GET", "/doubts/groups", params={"classId": class_id})


async def home_today(tool_context: ToolContext) -> Any:
    """The teacher's day: classes today, work to mark, what's due, who needs a look."""
    return await call(tool_context.state, "GET", "/home/today")


# --- Writes (confirm-gated) --------------------------------------------------------------


async def create_assignment(
    class_ids: list[int],
    title: str,
    question_ids: list[int],
    question_types: list[ItemType],
    tool_context: ToolContext,
    kind: AssignmentKind = "practice",
    due_at: str | None = None,
    instructions: str = "",
    assign_now: bool = True,
    confirmed: bool = False,
) -> Any:
    """Set work for one or more classes from bank questions. Needs the teacher's yes.

    Call first with confirmed=false to get the read-back, say it to the teacher, and call again
    with the same arguments and confirmed=true only after they agree.

    Args:
      class_ids: classes to set it for.
      title: e.g. "Refraction practice".
      question_ids: question ids from search_questions, in order.
      question_types: the type of each question, same order as question_ids.
      kind: practice, worksheet, test, quiz or practice_set.
      due_at: ISO date-time it's due, e.g. "2026-12-02T09:00:00+05:30". Required to assign now.
      instructions: optional note to students.
      assign_now: true assigns it now; false saves a draft.
      confirmed: true only after the teacher said yes to the read-back.
    """
    if len(question_ids) != len(question_types):
        return {"error": "question_ids and question_types must be the same length"}
    if assign_now and not due_at:
        return {"error": "due_at is required to assign now; ask the teacher when it's due"}
    args = {
        "class_ids": class_ids,
        "title": title,
        "question_ids": question_ids,
        "question_types": question_types,
        "kind": kind,
        "due_at": due_at,
        "instructions": instructions,
        "assign_now": assign_now,
    }
    when = f", due {due_at}" if due_at else ""
    verb = "Assign" if assign_now else "Save as a draft"
    read_back = (
        f'{verb} "{title}" ({kind}, {len(question_ids)} questions) '
        f"to {len(class_ids)} class(es){when}."
    )
    blocked = gate(tool_context.state, "create_assignment", args, read_back, confirmed)
    if blocked:
        return blocked
    body = {
        "classIds": class_ids,
        "title": title,
        "kind": kind,
        "instructions": instructions,
        "status": "assigned" if assign_now else "draft",
        "questions": [
            {"type": t, "questionId": q} for q, t in zip(question_ids, question_types, strict=True)
        ],
    }
    if due_at:
        body["dueAt"] = due_at
    return await call(tool_context.state, "POST", "/assignments", json=body)


async def release_assignment(
    assignment_id: int, tool_context: ToolContext, confirmed: bool = False
) -> Any:
    """Release marks and feedback of an assignment to students. Needs the teacher's yes.

    Args:
      assignment_id: the assignment id.
      confirmed: true only after the teacher said yes to the read-back.
    """
    args = {"assignment_id": assignment_id}
    read_back = f"Release marks for assignment {assignment_id} to students."
    blocked = gate(tool_context.state, "release_assignment", args, read_back, confirmed)
    if blocked:
        return blocked
    return await call(tool_context.state, "POST", f"/assignments/{assignment_id}/release")


async def remind_assignment(
    assignment_id: int,
    tool_context: ToolContext,
    student_ids: list[str] | None = None,
    confirmed: bool = False,
) -> Any:
    """Remind students who haven't handed in an assignment. Needs the teacher's yes.

    Args:
      assignment_id: the assignment id.
      student_ids: only these students; leave empty for everyone who hasn't handed in.
      confirmed: true only after the teacher said yes to the read-back.
    """
    ids = sorted(student_ids or [])
    args = {"assignment_id": assignment_id, "student_ids": ids}
    who = f"{len(ids)} student(s)" if ids else "everyone who hasn't handed in"
    read_back = f"Remind {who} about assignment {assignment_id}."
    blocked = gate(tool_context.state, "remind_assignment", args, read_back, confirmed)
    if blocked:
        return blocked
    body = {"studentIds": ids} if ids else {}
    return await call(tool_context.state, "POST", f"/assignments/{assignment_id}/remind", json=body)


async def save_attendance(
    class_id: int,
    date: str,
    student_ids: list[str],
    statuses: list[AttendanceStatus],
    tool_context: ToolContext,
    rest_present: bool = False,
    confirmed: bool = False,
) -> Any:
    """Save attendance for a class on a date. Needs the teacher's yes.

    Args:
      class_id: the class id.
      date: "YYYY-MM-DD".
      student_ids: students to mark, from class_roster.
      statuses: present, late or absent for each student, same order.
      rest_present: also mark everyone not listed present.
      confirmed: true only after the teacher said yes to the read-back.
    """
    if len(student_ids) != len(statuses):
        return {"error": "student_ids and statuses must be the same length"}
    pairs = sorted(zip(student_ids, statuses, strict=True))
    args = {"class_id": class_id, "date": date, "records": pairs, "rest_present": rest_present}
    counts = {s: statuses.count(s) for s in ("present", "late", "absent") if statuses.count(s)}
    summary = ", ".join(f"{n} {s}" for s, n in counts.items()) or "no one listed"
    rest = "; everyone else present" if rest_present else ""
    read_back = f"Save attendance for class {class_id} on {date}: {summary}{rest}."
    blocked = gate(tool_context.state, "save_attendance", args, read_back, confirmed)
    if blocked:
        return blocked
    body = {
        "date": date,
        "records": [{"studentId": sid, "status": st} for sid, st in pairs],
        "allPresent": rest_present,
    }
    return await call(tool_context.state, "PUT", f"/classes/{class_id}/attendance", json=body)


async def set_student_note(
    assignment_id: int,
    student_id: str,
    note: str,
    tool_context: ToolContext,
    confirmed: bool = False,
) -> Any:
    """Write the teacher's overall note on a student's hand-in. Needs the teacher's yes.

    Args:
      assignment_id: the assignment id.
      student_id: the student's id.
      note: the note text ("" clears it).
      confirmed: true only after the teacher said yes to the read-back.
    """
    args = {"assignment_id": assignment_id, "student_id": student_id, "note": note}
    read_back = f'Set the note on this hand-in to: "{note}".'
    blocked = gate(tool_context.state, "set_student_note", args, read_back, confirmed)
    if blocked:
        return blocked
    path = f"/assignments/{assignment_id}/students/{student_id}/note"
    return await call(tool_context.state, "PUT", path, json={"note": note})


READ_TOOLS = [
    list_classes,
    class_roster,
    class_assignments,
    report_overview,
    student_report,
    list_doubt_groups,
    home_today,
]
WRITE_TOOLS = [
    create_assignment,
    release_assignment,
    remind_assignment,
    save_attendance,
    set_student_note,
]
TOOLS = READ_TOOLS + WRITE_TOOLS

register_step_labels(
    {
        "list_classes": "Looked up your classes",
        "class_roster": "Checked the class list",
        "class_assignments": "Checked the class's assignments",
        "report_overview": "Read the class report",
        "student_report": "Read the student's report",
        "list_doubt_groups": "Read the open doubts",
        "home_today": "Checked your day",
    }
)


WRITES = {f.__name__: f for f in WRITE_TOOLS}


async def run_approved(action: str, args: dict[str, Any], user_token: str) -> Any:
    """Carry out a write the teacher approved in the chat: a voice-call proposal.

    No model is involved. It goes through the same gate as a text chat (read back, then
    confirmed), so the same checks and the same tarklo-server call run, as the teacher.
    """
    fn = WRITES.get(action)
    if fn is None:
        return {"error": f"unknown action {action!r}"}
    params = dict(args)
    if action == "save_attendance":
        # The proposal stores sorted (student, status) pairs; the tool takes two lists.
        records = params.pop("records", [])
        params["student_ids"] = [r[0] for r in records]
        params["statuses"] = [r[1] for r in records]
    ctx = SimpleNamespace(state={USER_TOKEN: user_token})
    read_back = await fn(**params, tool_context=ctx)
    if not isinstance(read_back, dict) or read_back.get("status") != "needs_confirmation":
        return read_back  # an argument the tool refuses (e.g. no due date)
    return await fn(**params, tool_context=ctx, confirmed=True)

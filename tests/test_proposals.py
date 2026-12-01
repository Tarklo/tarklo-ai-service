"""Voice calls propose changes; the teacher approves them in the chat after the call."""

import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient
from google.adk.events.event import Event
from google.genai import types

from app.main import app
from app.runtime import live
from app.tools import zuro as teacher
from app.tools.confirm import PENDING, VOICE, action_id, gate
from app.tools.server import USER_TOKEN


def test_in_a_call_a_write_is_only_proposed():
    state = {VOICE: True}
    r = gate(state, "remind_assignment", {"assignment_id": 5}, "Remind everyone.", confirmed=False)
    assert r["status"] == "proposed"
    assert r["action"] == "remind_assignment"
    assert r["args"] == {"assignment_id": 5}
    assert r["action_id"] == action_id("remind_assignment", {"assignment_id": 5})
    assert PENDING not in state  # nothing waits for a spoken yes
    # Passing confirmed=true in a call still writes nothing.
    again = gate(state, "remind_assignment", {"assignment_id": 5}, "x", confirmed=True)
    assert again["status"] == "proposed"


def test_a_call_write_tool_never_reaches_the_server(fake_server):
    ctx = SimpleNamespace(state={VOICE: True, USER_TOKEN: "jwt"})
    out = asyncio.run(teacher.release_assignment(9, ctx, confirmed=True))
    assert out["status"] == "proposed"
    assert fake_server.calls == []


def test_a_proposal_goes_to_the_client_as_its_own_frame():
    resp = types.Part(
        function_response=types.FunctionResponse(
            name="save_attendance",
            response={
                "status": "proposed",
                "action_id": "a1",
                "action": "save_attendance",
                "args": {"class_id": 1},
                "read_back": "Save attendance.",
            },
        )
    )
    ev = Event(author="zuro_live", content=types.Content(role="user", parts=[resp]))
    assert live.event_messages(ev) == [
        {
            "type": "proposal",
            "actionId": "a1",
            "action": "save_attendance",
            "args": {"class_id": 1},
            "readBack": "Save attendance.",
        }
    ]


def test_an_approved_proposal_runs_as_the_teacher(fake_server):
    fake_server.routes["PUT /classes/3/attendance"] = {"saved": 2}
    # Exactly what a call proposed (records as JSON turns them: lists).
    proposal = gate(
        {VOICE: True},
        "save_attendance",
        {
            "class_id": 3,
            "date": "2026-12-02",
            "records": [["s1", "absent"], ["s2", "absent"]],
            "rest_present": True,
        },
        "x",
        False,
    )
    out = asyncio.run(teacher.run_approved(proposal["action"], proposal["args"], "jwt-teacher"))
    assert out == {"saved": 2}
    [call] = fake_server.calls
    assert call["auth"] == "Bearer jwt-teacher"
    assert call["body"]["allPresent"] is True
    assert {r["studentId"] for r in call["body"]["records"]} == {"s1", "s2"}


def test_run_endpoint_reports_refusals(fake_server):
    client = TestClient(app)
    r = client.post("/v1/zuro/actions/run", json={"action": "drop_database", "args": {}})
    assert r.json()["ok"] is False
    # A write the tool itself refuses (assign now with no due date) comes back as an error too.
    r = client.post(
        "/v1/zuro/actions/run",
        json={
            "action": "create_assignment",
            "args": {
                "class_ids": [1],
                "title": "T",
                "question_ids": [1],
                "question_types": ["mcq"],
                "assign_now": True,
            },
        },
    )
    assert r.json() == {
        "ok": False,
        "error": "due_at is required to assign now; ask the teacher when it's due",
    }
    assert fake_server.calls == []

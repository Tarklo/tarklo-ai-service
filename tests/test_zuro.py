import asyncio
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.graphs import zuro as zuro_graph
from app.main import app
from app.providers.fake import FakeCall, FakeLlm
from tests.conftest import parse_sse

HEADERS = {"X-User-Token": "jwt-teacher"}


def body(message="hi", history=None, context=None, chat="c1"):
    return {
        "chatId": chat,
        "userId": "t1",
        "message": message,
        "history": history or [],
        "context": context or [],
    }


@pytest.fixture
def client():
    return TestClient(app)


def post(client, **kw):
    r = client.post("/v1/zuro/reply", json=body(**kw), headers=HEADERS)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["x-accel-buffering"] == "no"
    return parse_sse(r.text)


def test_reply_streams_steps_card_tokens_done(client, fake_server):
    fake_server.routes["GET /classes"] = [{"id": 3, "name": "9B", "subject": "Physics"}]
    card = {
        "kind": "students",
        "items": [{"student": {"id": "s1", "name": "Riya"}, "lines": ["x"]}],
    }
    FakeLlm.script["zuro"] = [
        FakeCall("list_classes"),
        FakeCall("show_card", card),
        "Riya needs a look in 9B",
    ]
    events = post(client, message="who needs a look in 9B?")
    names = [e for e, _ in events]
    assert names[0] == "step" and events[0][1] == {"text": "Looked up your classes"}
    assert names[1] == "card" and events[1][1] == card
    tokens = [d["text"] for e, d in events if e == "token"]
    assert len(tokens) > 1 and "".join(tokens).strip() == "Riya needs a look in 9B"
    assert names[-1] == "done"
    done = events[-1][1]
    assert done == {
        "text": "Riya needs a look in 9B",
        "steps": ["Looked up your classes"],
        "card": card,
        "sources": [],
        "escalation": None,
    }
    # Tools call tarklo-server as the teacher.
    assert fake_server.calls[0]["auth"] == "Bearer jwt-teacher"


def test_history_and_context_reach_the_model(client):
    FakeLlm.script["zuro"] = ["ok"]
    post(
        client,
        message="and now?",
        history=[{"role": "teacher", "text": "hello"}, {"role": "zuro", "text": "hi there"}],
        context=[{"kind": "class", "id": "3", "label": "9B"}],
    )
    req = FakeLlm.seen[0]
    roles = [(c.role, c.parts[0].text) for c in req.contents]
    assert roles == [("user", "hello"), ("model", "hi there"), ("user", "and now?")]
    system = str(req.config.system_instruction)
    assert "class 9B (id 3)" in system
    assert "{today}" not in system and "{chat_context}" not in system


def test_write_needs_read_back_then_runs_on_next_request(client, fake_server):
    fake_server.routes["POST /assignments/5/remind"] = {"reminded": 4}

    FakeLlm.script["zuro"] = [
        FakeCall("remind_assignment", {"assignment_id": 5}),
        "I'll remind everyone who hasn't handed in. Shall I go ahead?",
    ]
    first = post(client, message="remind them", chat="c9")
    confirm = [d for e, d in first if e == "needs_confirmation"]
    assert len(confirm) == 1 and "Remind everyone" in confirm[0]["readBack"]
    assert confirm[0]["actionId"]
    assert fake_server.calls == []  # nothing written yet

    FakeLlm.script["zuro"] = [
        FakeCall("remind_assignment", {"assignment_id": 5, "confirmed": True}),
        "Done, 4 reminded.",
    ]
    post(client, message="yes", chat="c9")
    assert [(c["method"], c["path"]) for c in fake_server.calls] == [
        ("POST", "/assignments/5/remind")
    ]


def test_confirmed_write_without_read_back_is_refused(client, fake_server):
    FakeLlm.script["zuro"] = [
        FakeCall("remind_assignment", {"assignment_id": 5, "confirmed": True}),
        "Let me check first.",
    ]
    post(client, message="remind", chat="c10")
    assert fake_server.calls == []
    response = FakeLlm.seen[1].contents[-1].parts[0].function_response.response
    assert response["status"] == "refused"


def test_confirmation_is_per_chat(client, fake_server):
    FakeLlm.script["zuro"] = [FakeCall("release_assignment", {"assignment_id": 7}), "Shall I?"]
    post(client, chat="a")
    FakeLlm.script["zuro"] = [
        FakeCall("release_assignment", {"assignment_id": 7, "confirmed": True}),
        "ok",
    ]
    post(client, chat="b")  # a different chat can't use chat a's read-back
    assert fake_server.calls == []


def test_create_assignment_body(client, fake_server):
    fake_server.routes["POST /assignments"] = [{"id": 1}]
    args = {
        "class_ids": [3],
        "title": "Refraction practice",
        "question_ids": [10, 11],
        "question_types": ["mcq", "nat"],
        "due_at": "2026-12-02T09:00:00+05:30",
    }
    FakeLlm.script["zuro"] = [FakeCall("create_assignment", args), "Shall I?"]
    post(client, chat="c2")
    FakeLlm.script["zuro"] = [FakeCall("create_assignment", {**args, "confirmed": True}), "Set."]
    post(client, chat="c2")
    (call,) = fake_server.calls
    assert call["body"] == {
        "classIds": [3],
        "title": "Refraction practice",
        "kind": "practice",
        "instructions": "",
        "status": "assigned",
        "questions": [{"type": "mcq", "questionId": 10}, {"type": "nat", "questionId": 11}],
        "dueAt": "2026-12-02T09:00:00+05:30",
    }


def test_search_questions_params(client, fake_server):
    fake_server.routes["GET /questions"] = [{"id": 1, "type": "mcq", "text": "Q"}]
    FakeLlm.script["zuro"] = [
        FakeCall("search_questions", {"query": "refraction", "difficulty": "easy"}),
        "Found one.",
    ]
    post(client)
    assert fake_server.calls[0]["params"] == {"q": "refraction", "difficulty": "easy"}


def test_zuro_calls_a_standalone_agent(client):
    FakeLlm.script["zuro"] = [
        FakeCall(
            "notes",
            {"request": {"kind": "nudge", "studentName": "Riya", "facts": ["Test on Friday"]}},
        ),
        "Here's a nudge for Riya.",
    ]
    FakeLlm.script["notes"] = ['{"text": "Riya, your test is on Friday.", "subject": "Test"}']
    events = post(client, message="nudge Riya")
    assert ("step", {"text": "Drafted a note"}) in events
    fn = FakeLlm.seen[-1].contents[-1].parts[0].function_response
    assert fn.name == "notes"
    assert fn.response["text"] == "Riya, your test is on Friday."


def test_tools_cover_teacher_agents_and_practice():
    names = {getattr(t, "name", getattr(t, "__name__", None)) for t in zuro_graph.tools()}
    assert {"list_classes", "create_assignment", "save_attendance", "make_practice_set"} <= names
    assert {"variants", "marking", "notes", "attendance"} <= names
    assert "extractor" not in names


def test_model_outage_becomes_ai_unavailable(client, monkeypatch):
    from app.providers.specs import ProviderError

    def boom():
        raise ProviderError("GOOGLE_API_KEY is required")

    monkeypatch.setattr(zuro_graph, "zuro_agent", boom)
    events = post(client)
    assert events == [
        ("error", {"code": "ai_unavailable", "message": "GOOGLE_API_KEY is required"})
    ]


# --- Real HTTP: tokens must arrive one by one, not in one block ------------------------------


@pytest.fixture
def live_server():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def test_tokens_arrive_incrementally_over_http(live_server):
    FakeLlm.delay = 0.1
    FakeLlm.script["zuro"] = ["one two three four five six"]

    async def collect():
        arrivals = []
        async with httpx.AsyncClient(timeout=10) as http:
            async with http.stream(
                "POST", f"{live_server}/v1/zuro/reply", json=body(), headers=HEADERS
            ) as r:
                assert r.headers["x-accel-buffering"] == "no"
                async for line in r.aiter_lines():
                    if line.startswith("event: "):
                        arrivals.append((line.removeprefix("event: "), time.monotonic()))
        return arrivals

    arrivals = asyncio.run(collect())
    tokens = [t for e, t in arrivals if e == "token"]
    assert len(tokens) == 6
    # Six chunks 0.1 s apart: the first must reach the client well before the last.
    assert tokens[-1] - tokens[0] > 0.3
    assert arrivals[-1][0] == "done"


def test_reply_times_out_with_ai_unavailable():
    from app.runtime.sse import reply_stream

    async def slow():
        await asyncio.sleep(1)
        yield  # pragma: no cover

    async def collect():
        return [c async for c in reply_stream(slow(), speakers={"zuro"}, timeout_s=0.05)]

    events = parse_sse("".join(asyncio.run(collect())))
    assert events == [
        (
            "error",
            {"code": "ai_unavailable", "message": "The reply took too long. Please try again."},
        )
    ]


def test_zuro_tool_names_are_unique():
    """Gemini rejects a request with two tools of the same name."""
    from app.graphs.zuro import zuro_agent

    names = [getattr(t, "name", getattr(t, "__name__", "")) for t in zuro_agent().tools]
    dupes = {n for n in names if names.count(n) > 1}
    assert not dupes, dupes


def test_live_context_chips_are_read_and_bad_ones_dropped():
    from app.routers.zuro import _chips

    raw = '[{"kind":"class","id":"7","label":"10 B"},{"kind":"planet","id":"x","label":"Mars"}]'
    assert _chips(raw) == [{"kind": "class", "id": "7", "label": "10 B"}]
    assert _chips("") == [] and _chips("not json") == [] and _chips('{"kind":"class"}') == []

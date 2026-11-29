import base64

import pytest
from fastapi.testclient import TestClient

from app.graphs.pilo import FALLBACK_HINT
from app.main import app
from app.providers.fake import FakeLlm
from tests.conftest import parse_sse

HEADERS = {"X-User-Token": "jwt-student"}
INTAKE = '{"ask": "Why is the image inverted?", "language": "en"}'
OK = '{"leaks": false, "reason": ""}'
LEAK = '{"leaks": true, "reason": "states the answer"}'
STAY = '{"send_to_teacher": false, "summary": ""}'


@pytest.fixture
def client():
    return TestClient(app)


def ask(client, **extra):
    payload = {"chatId": "p1", "userId": "s1", "message": "why inverted?", **extra}
    r = client.post("/v1/pilo/reply", json=payload, headers=HEADERS)
    assert r.status_code == 200, r.text
    assert r.headers["x-accel-buffering"] == "no"
    return parse_sse(r.text)


def reply_text(events):
    return "".join(d["text"] for e, d in events if e == "token")


def test_approved_hint_streams_after_guard(client):
    FakeLlm.script.update(
        pilo_intake=[INTAKE],
        pilo_tutor=["Think about where the reflected rays meet. Which side of the mirror?"],
        pilo_guard=[OK],
        pilo_escalation=[STAY],
    )
    events = ask(client)
    assert reply_text(events).strip() == (
        "Think about where the reflected rays meet. Which side of the mirror?"
    )
    assert len([e for e, _ in events if e == "token"]) > 1  # chunked for the UI
    assert events[-1][0] == "done"
    assert events[-1][1]["escalation"] is None
    assert not any(e == "escalation" for e, _ in events)


def test_leaked_hint_is_rewritten_and_never_sent(client):
    FakeLlm.script.update(
        pilo_intake=[INTAKE],
        pilo_tutor=["The answer is 42 cm.", "Which formula links u, v and f?"],
        pilo_guard=[LEAK, OK],
        pilo_escalation=[STAY],
    )
    events = ask(client)
    text = reply_text(events)
    assert "42" not in text
    assert text.strip() == "Which formula links u, v and f?"
    # The tutor's retry was told why.
    retry_input = FakeLlm.seen[3].contents[-1].parts[0].text
    assert "gave too much away" in retry_input and "states the answer" in retry_input


def test_safe_fallback_after_two_retries(client):
    FakeLlm.script.update(
        pilo_intake=['{"ask": "x", "language": "hinglish"}'],
        pilo_tutor=["answer 1", "answer 2", "answer 3"],
        pilo_guard=[LEAK, LEAK, LEAK],
        pilo_escalation=[STAY],
    )
    text = reply_text(ask(client))
    assert text.strip() == FALLBACK_HINT["hinglish"]
    assert "answer" not in text


def test_escalation_offered(client):
    FakeLlm.script.update(
        pilo_intake=[INTAKE],
        pilo_tutor=["Try drawing the rays."],
        pilo_guard=[OK],
        pilo_escalation=['{"send_to_teacher": true, "summary": "Stuck on ray diagrams in Q3."}'],
    )
    events = ask(client)
    assert ("escalation", {"summary": "Stuck on ray diagrams in Q3."}) in events
    assert events[-1][1]["escalation"] == {"summary": "Stuck on ray diagrams in Q3."}


def test_question_context_and_photo_reach_the_agents(client, fake_server):
    fake_server.routes["GET /me/assignments/12"] = {
        "classId": 4,
        "piloHints": True,
        "questions": [
            {"id": 88, "text": "Find f for a mirror", "draft": {"response": "f = 10"}},
            {"id": 89, "text": "Other"},
        ],
        "answerKey": [{"questionId": 88, "answer": "-15 cm"}],
    }
    fake_server.routes["GET /classes/4/materials"] = [{"title": "Mirrors notes"}]
    FakeLlm.script.update(
        pilo_intake=[INTAKE],
        pilo_tutor=["Check the sign convention."],
        pilo_guard=[OK],
        pilo_escalation=[STAY],
    )
    photo = base64.b64encode(b"\x89PNG fake").decode()
    ask(
        client,
        assignmentId=12,
        questionId=88,
        attachments=[{"mimeType": "image/png", "data": photo}],
        history=[{"role": "student", "text": "hi"}, {"role": "pilo", "text": "hello"}],
    )
    intake_req, tutor_req, guard_req = FakeLlm.seen[:3]
    parts = intake_req.contents[-1].parts
    assert any(p.inline_data and p.inline_data.mime_type == "image/png" for p in parts)
    assert "Student: hi" in str(intake_req.config.system_instruction)
    tutor_system = str(tutor_req.config.system_instruction)
    assert "Find f for a mirror" in tutor_system
    assert "f = 10" in tutor_system
    assert "Mirrors notes" in tutor_system
    assert "-15 cm" in str(guard_req.config.system_instruction)
    assert {c["auth"] for c in fake_server.calls} == {"Bearer jwt-student"}


def test_missing_ids_still_answer(client, fake_server):
    FakeLlm.script.update(
        pilo_intake=[INTAKE], pilo_tutor=["Hint."], pilo_guard=[OK], pilo_escalation=[STAY]
    )
    assert reply_text(ask(client)).strip() == "Hint."
    assert fake_server.calls == []


def test_bad_attachment_rejected(client):
    r = client.post(
        "/v1/pilo/reply",
        json={
            "chatId": "p",
            "userId": "s",
            "message": "m",
            "attachments": [{"mimeType": "text/html", "data": "eA=="}],
        },
    )
    assert r.status_code == 400


def test_wrong_shaped_model_output_ends_with_error(client):
    FakeLlm.script.update(pilo_intake=["this is not json"])
    events = ask(client)
    assert events[-1][0] == "error"
    assert events[-1][1]["code"] == "ai_unavailable"
    assert not any(e == "token" for e, _ in events)

"""The practice-set graph on the fake model, against a fake tarklo-server."""

import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents import registry
from app.config import get_settings
from app.graphs import practice
from app.providers.fake import FakeCall, FakeLlm
from app.routers import practice as practice_router
from app.runtime import runner
from app.tools import server

BANK = [
    {
        "id": 11,
        "type": "nat",
        "text": "A concave mirror has f = -10 cm. Object at -30 cm. Find v.",
        "points": 2,
        "difficulty": "medium",
        "answer": "-15",
        "options": [],
    },
    {
        "id": 12,
        "type": "subjective",
        "text": "Define focal length.",
        "points": 1,
        "difficulty": "easy",
    },
]


def reset_models() -> None:
    get_settings.cache_clear()
    FakeLlm.reset()
    registry.reset_cache()
    practice.reset_cache()
    runner._runners.clear()


@pytest.fixture
def seen_requests(monkeypatch):
    """Point tools at a fake tarklo-server; returns the requests it received."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/api/v1/questions":
            return httpx.Response(200, json=BANK)
        return httpx.Response(404, json={"message": "not found"})

    def factory(token: str) -> server.TarkloServer:
        return server.TarkloServer(
            token, base_url="http://server", transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(server, "server_factory", factory)
    return seen


@pytest.fixture
def client(monkeypatch, seen_requests):
    monkeypatch.setenv("TEXT_PROVIDER", "fake")
    monkeypatch.setenv("TEXT_MODEL", "x")
    reset_models()
    app = FastAPI()
    app.include_router(practice_router.router)
    yield TestClient(app)
    reset_models()


PLAN = json.dumps(
    {
        "topic": "mirror formula",
        "searchTerms": ["concave mirror"],
        "count": 2,
        "easy": 1,
        "medium": 1,
    }
)


def draft(answer: str = "-15") -> str:
    return json.dumps(
        {
            "questions": [
                {
                    "number": 1,
                    "source": "bank",
                    "bankQuestionId": 12,
                    "type": "subjective",
                    "text": "Define focal length.",
                    "points": 1,
                    "difficulty": "easy",
                },
                {
                    "number": 2,
                    "source": "new",
                    "type": "nat",
                    "text": "f = -10 cm, u = -30 cm. Find v.",
                    "points": 2,
                    "difficulty": "medium",
                    "answer": answer,
                    "formula": "1/(1/f - 1/u)",
                    "values": {"f": -10, "u": -30},
                },
            ]
        }
    )


NOT_OK = json.dumps({"ok": False, "issues": [{"number": 2, "problem": "Answer is wrong"}]})
OK = json.dumps({"ok": True})
REVIEW = json.dumps({"keep": [1, 2], "summary": "2 questions on the mirror formula."})
BODY = {"topic": "mirror formula", "count": 2}


def test_fix_then_ok(client, seen_requests):
    FakeLlm.script["practice_planner"] = [PLAN]
    FakeLlm.script["practice_generator"] = [draft("-20"), draft("-15")]
    FakeLlm.script["practice_verifier"] = [NOT_OK, OK]
    FakeLlm.script["practice_reviewer"] = [REVIEW]

    r = client.post("/v1/practice-sets", json=BODY, headers={"X-User-Token": "tok"})
    assert r.status_code == 200, r.text
    out = practice.PracticeProposal.model_validate(r.json())
    assert [q.number for q in out.questions] == [1, 2]
    assert out.questions[1].answer == "-15"
    assert out.card.kind == "questions" and out.card.items[1].text.startswith("f = -10")
    assert out.warnings == []
    assert FakeLlm.script["practice_generator"] == []  # the generator ran twice
    # The bank search went to the server as the teacher.
    assert seen_requests[0].headers["Authorization"] == "Bearer tok"
    assert seen_requests[0].url.params["q"] == "concave mirror"
    # The retry carried the issues back to the generator.
    fix_input = [
        req for req in FakeLlm.seen if "previousDraft" in (req.contents[-1].parts[-1].text or "")
    ]
    assert len(fix_input) == 1 and "Answer is wrong" in fix_input[0].contents[-1].parts[-1].text


def test_retries_stop_at_the_cap_and_bad_numbers_are_dropped(client):
    FakeLlm.script["practice_planner"] = [PLAN]
    # The new question's answer never checks out against its formula (v = -15).
    FakeLlm.script["practice_generator"] = [draft("-20")] * (practice.MAX_FIXES + 2)
    FakeLlm.script["practice_verifier"] = [NOT_OK] * (practice.MAX_FIXES + 2)
    FakeLlm.script["practice_reviewer"] = [REVIEW]

    r = client.post("/v1/practice-sets", json=BODY)
    assert r.status_code == 200, r.text
    out = r.json()
    # 1 first draft + MAX_FIXES retries, then on to the reviewer.
    assert len(FakeLlm.script["practice_generator"]) == 1
    assert [q["text"] for q in out["questions"]] == ["Define focal length."]
    assert any("didn't check out" in w for w in out["warnings"])
    assert any("Q2: Answer is wrong" in w for w in out["warnings"])


def test_numeric_check_catches_what_the_verifier_missed(client):
    FakeLlm.script["practice_planner"] = [PLAN]
    FakeLlm.script["practice_generator"] = [draft("-20"), draft("-15")]
    FakeLlm.script["practice_verifier"] = [OK, OK]  # the verifier wrongly passes the first draft
    FakeLlm.script["practice_reviewer"] = [REVIEW]

    out = client.post("/v1/practice-sets", json=BODY).json()
    assert FakeLlm.script["practice_generator"] == []
    assert out["questions"][1]["answer"] == "-15" and out["warnings"] == []


def test_verifier_can_use_compute(client):
    FakeLlm.script["practice_planner"] = [PLAN]
    FakeLlm.script["practice_generator"] = [draft()]
    FakeLlm.script["practice_verifier"] = [
        FakeCall("compute", {"expression": "1/(1/f - 1/u)", "variables": {"f": -10, "u": -30}}),
        OK,
    ]
    FakeLlm.script["practice_reviewer"] = [REVIEW]
    out = client.post("/v1/practice-sets", json=BODY).json()
    assert len(out["questions"]) == 2


def test_missing_provider_key_is_503(client, monkeypatch):
    monkeypatch.setenv("TEXT_PROVIDER", "openai")
    monkeypatch.setenv("TEXT_MODEL", "some-model")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    reset_models()
    r = client.post("/v1/practice-sets", json=BODY)
    assert r.status_code == 503 and r.json()["code"] == "ai_unavailable"


def test_workflow_shape():
    assert practice.numeric_issues(practice.Draft.model_validate_json(draft("-15"))) == []
    issues = practice.numeric_issues(practice.Draft.model_validate_json(draft("-20")))
    assert [i.number for i in issues] == [2]

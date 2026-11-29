"""Standalone agents through /v1/agents/*, on the scripted fake model."""

import asyncio
import base64
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents import registry
from app.config import get_settings
from app.providers.fake import FakeCall, FakeLlm
from app.routers import agents as agents_router
from app.runtime import runner


def reset_models() -> None:
    get_settings.cache_clear()
    FakeLlm.reset()
    registry.reset_cache()
    runner._runners.clear()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("TEXT_PROVIDER", "fake")
    monkeypatch.setenv("TEXT_MODEL", "x")
    monkeypatch.setenv("MARKING_CONCURRENCY", "2")
    reset_models()
    app = FastAPI()
    app.include_router(agents_router.router)
    yield TestClient(app)
    reset_models()


ROSTER = [
    {"studentId": "s1", "name": "Riya Sharma"},
    {"studentId": "s2", "name": "Aman Verma"},
    {"studentId": "s3", "name": "Priya Singh"},
]

# name → (request body, scripted model replies, check on the response)
CASES = {
    "variants": (
        {
            "questionText": "A car starts at 10 m/s and speeds up at 2 m/s² for 5 s. Final speed?",
            "answer": "20 m/s",
            "variables": {
                "u": {"value": 10, "min": 5, "max": 30},
                "a": {"value": 2},
                "t": {"value": 5},
            },
            "answerFormula": "u + a*t",
            "count": 1,
        },
        [
            FakeCall("compute", {"expression": "u + a*t", "variables": {"u": 12, "a": 3, "t": 4}}),
            json.dumps(
                {
                    "variants": [
                        {
                            "values": {"u": 12, "a": 3, "t": 4},
                            "text": "A car starts at 12 m/s and speeds up at 3 m/s² for 4 s.",
                            "answer": "24 m/s",
                            "formula": "u + a*t",
                        }
                    ]
                }
            ),
        ],
        lambda r: r["variants"][0]["checked"] is True,
    ),
    "splitter": (
        {"questionText": "Derive the lens formula and use it.", "totalPoints": 5},
        [
            json.dumps(
                {
                    "parts": [
                        {"label": "a", "text": "Draw the ray diagram.", "points": 2},
                        {"label": "b", "text": "Derive 1/v - 1/u = 1/f.", "points": 3},
                    ]
                }
            )
        ],
        lambda r: r["pointsMatch"] is True and len(r["parts"]) == 2,
    ),
    "marking": (
        {
            "questionText": "State Snell's law.",
            "maxMarks": 2,
            "markingPoints": [
                {"description": "Ratio of sines", "points": 1},
                {"description": "Constant for a pair of media", "points": 1},
            ],
            "answers": [{"answerId": "a1", "studentId": "s1", "text": "sin i / sin r is constant"}],
        },
        [
            json.dumps(
                {"met": [0, 1, 7], "suggestedMark": 5, "feedback": "Good.", "confidence": "high"}
            )
        ],
        # Unknown index 7 dropped; the mark follows the ticks, not the model's 5.
        lambda r: (
            r["suggestions"][0]["met"] == [0, 1] and r["suggestions"][0]["suggestedMark"] == 2
        ),
    ),
    "extractor": (
        {"fileBase64": base64.b64encode(b"%PDF-1.4 fake").decode(), "mimeType": "application/pdf"},
        [
            json.dumps(
                {"questions": [{"type": "nat", "text": "Find the focal length.", "points": 2}]}
            )
        ],
        lambda r: r["questions"][0]["type"] == "nat",
    ),
    "doubt_reply": (
        {"studentName": "Riya", "doubtText": "Why is the image distance negative?"},
        [
            json.dumps(
                {"reply": "Riya, check which side the image forms.", "suggestsPractice": False}
            )
        ],
        lambda r: r["reply"].startswith("Riya"),
    ),
    "doubt_groups": (
        {"className": "10A", "doubts": [{"studentName": "Aman", "text": "sign of f?"}]},
        [
            json.dumps(
                {"summary": "Signs of f confuse them.", "themes": [{"label": "Signs", "count": 1}]}
            )
        ],
        lambda r: r["themes"][0]["count"] == 1,
    ),
    "report_narrator": (
        {"scope": "class", "name": "10A", "data": {"average": 0.62, "trend": [0.7, 0.62]}},
        [
            json.dumps(
                {"headline": "62% average, down 8 points.", "points": ["Ray diagrams weakest"]}
            )
        ],
        lambda r: r["headline"].startswith("62%"),
    ),
    "notes": (
        {"kind": "reminder", "studentName": "Aman", "facts": ["Refraction test due Friday"]},
        [
            json.dumps(
                {"text": "Aman, the refraction test is due Friday.", "subject": "Test due Friday"}
            )
        ],
        lambda r: "Friday" in r["text"],
    ),
    "mistakes": (
        {
            "questions": [
                {"number": "1", "text": "Q1", "maxMarks": 3, "marks": 1},
                {"number": "2", "text": "Q2", "maxMarks": 2, "marks": 2},
            ]
        },
        [
            json.dumps(
                {
                    "summary": "Most marks went on Q1.",
                    "items": [
                        {"number": "1", "lost": 9, "why": "No formula.", "fix": "Write it."},
                        {"number": "2", "lost": 1, "why": "x", "fix": "y"},
                    ],
                }
            )
        ],
        # Q2 lost nothing, so it goes; Q1's lost marks come from the data, not the model.
        lambda r: [i["number"] for i in r["items"]] == ["1"] and r["items"][0]["lost"] == 2,
    ),
    "attendance": (
        {"transcript": "sab present, bas Aman absent", "roster": ROSTER, "defaultStatus": "none"},
        [json.dumps({"present": ["s1", "s3", "s99"], "absent": ["s2"]})],
        lambda r: r["present"] == ["s1", "s3"] and r["absent"] == ["s2"] and r["unmentioned"] == [],
    ),
}


def test_every_agent_has_a_case():
    assert set(CASES) == set(registry.AGENTS)


@pytest.mark.parametrize("name", sorted(CASES))
def test_agent_route_returns_valid_output(client, name):
    body, replies, check = CASES[name]
    FakeLlm.script[name] = list(replies)
    r = client.post(f"/v1/agents/{name}", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    registry.AGENTS[name].output_model.model_validate(out)
    assert check(out), out


def test_variants_drops_a_wrong_answer(client):
    body = dict(CASES["variants"][0], count=2)
    FakeLlm.script["variants"] = [
        json.dumps(
            {
                "variants": [
                    {"values": {"u": 12, "a": 3, "t": 4}, "text": "ok", "answer": "24 m/s"},
                    {"values": {"u": 6, "a": 2, "t": 5}, "text": "wrong", "answer": "17 m/s"},
                    {"values": {"u": 40, "a": 2, "t": 5}, "text": "too fast", "answer": "50 m/s"},
                ]
            }
        )
    ]
    out = client.post("/v1/agents/variants", json=body).json()
    assert [v["text"] for v in out["variants"]] == ["ok"]
    assert any("doesn't match 16" in d for d in out["dropped"])
    assert any("outside its limits" in d for d in out["dropped"])


def test_variants_without_a_formula_is_dropped(client):
    body = {k: v for k, v in CASES["variants"][0].items() if k != "answerFormula"}
    FakeLlm.script["variants"] = [
        json.dumps({"variants": [{"values": {"u": 1, "a": 1, "t": 1}, "text": "t", "answer": "2"}]})
    ]
    out = client.post("/v1/agents/variants", json=body).json()
    assert out["variants"] == [] and "no formula" in out["dropped"][0]


def test_marking_runs_answers_concurrently_within_the_limit(client, monkeypatch):
    live = peak = 0

    async def fake_call(name, output_model, text, parts, user_id, user_token):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await asyncio.sleep(0.02)
        live -= 1
        if '"answer":"bad"' in text:
            raise registry.AgentOutputError("bad shape")
        return output_model(met=[0], suggested_mark=1, feedback="ok")

    monkeypatch.setattr(registry, "_call", fake_call)
    body = dict(CASES["marking"][0])
    body["answers"] = [{"answerId": f"a{i}", "text": "x"} for i in range(5)] + [
        {"answerId": "a5", "text": "bad"}
    ]
    out = client.post("/v1/agents/marking", json=body).json()
    assert peak == 2
    assert len(out["suggestions"]) == 5 and out["failed"] == ["a5"]


def test_extractor_sends_the_file_as_an_attachment(client):
    body, replies, _ = CASES["extractor"]
    FakeLlm.script["extractor"] = list(replies)
    assert client.post("/v1/agents/extractor", json=body).status_code == 200
    parts = FakeLlm.seen[-1].contents[-1].parts
    assert parts[0].inline_data.mime_type == "application/pdf"
    assert "fileBase64" not in (parts[-1].text or "")


def test_missing_provider_key_is_503(client, monkeypatch):
    monkeypatch.setenv("TEXT_PROVIDER", "anthropic")
    monkeypatch.setenv("TEXT_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    reset_models()
    body, _, _ = CASES["notes"]
    r = client.post("/v1/agents/notes", json=body)
    assert r.status_code == 503 and r.json()["code"] == "ai_unavailable"


def test_wrong_shaped_answer_is_502(client):
    FakeLlm.script["notes"] = ["this is not json"]
    body, _, _ = CASES["notes"]
    r = client.post("/v1/agents/notes", json=body)
    assert r.status_code == 502 and r.json()["code"] == "bad_model_output"


def test_agents_are_single_turn_and_named_after_their_key(monkeypatch):
    monkeypatch.setenv("TEXT_PROVIDER", "fake")
    monkeypatch.setenv("TEXT_MODEL", "x")
    reset_models()
    for name, defn in registry.AGENTS.items():
        agent = defn.build()
        assert agent.name == name and agent.mode == "single_turn" and agent.output_schema
    reset_models()

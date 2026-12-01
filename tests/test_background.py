"""Practice sets built in the background and delivered to tarklo-server's chat and bell."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from google.adk.events.event import Event
from google.genai import types

from app.agents.registry import AgentOutputError
from app.graphs import zuro
from app.graphs.practice import CardItem, PracticeProposal, PracticeQuestion, QuestionsCard
from app.runtime import background, live
from app.tools.server import USER_TOKEN


@pytest.fixture
def server(monkeypatch):
    """A fake tarklo-server that records background results. Set `.statuses` to script replies."""
    got: list[dict] = []
    calls = SimpleNamespace(got=got, statuses=[], headers=[])

    def handle(request: httpx.Request) -> httpx.Response:
        got.append(json.loads(request.content))
        calls.headers.append(request.headers.get("x-internal-token"))
        assert request.url.path == background.RESULT_PATH
        status = calls.statuses.pop(0) if calls.statuses else 201
        return httpx.Response(status, json={"messageId": 1})

    monkeypatch.setattr(background, "transport", httpx.MockTransport(handle))

    async def no_sleep(_):
        return None

    monkeypatch.setattr(background, "pause", no_sleep)
    return calls


def proposal() -> PracticeProposal:
    q = PracticeQuestion(number=1, source="bank", bank_question_id=12, type="mcq", text="Find f")
    new = PracticeQuestion(number=2, source="new", type="nat", text="Find v")
    item = CardItem(number=1, text="Find f", points=1, difficulty="easy", type="mcq")
    return PracticeProposal(
        topic="lens formula",
        summary="Two on sign convention.",
        questions=[q, new],
        card=QuestionsCard(items=[item]),
    )


def ctx(chat_id: str | None = "7"):
    state = {USER_TOKEN: "tok"}
    if chat_id:
        state[background.CHAT_ID] = chat_id
    return SimpleNamespace(state=state, user_id="u-1")


REQ = {"topic": "lens formula", "count": 2}


async def _test_practice_set_runs_in_the_background(monkeypatch, server):
    started = asyncio.Event()
    release = asyncio.Event()

    async def build(req, *, user_id, user_token):
        assert (req.topic, user_id, user_token) == ("lens formula", "u-1", "tok")
        started.set()
        await release.wait()
        return proposal()

    monkeypatch.setattr(zuro, "build_practice_set", build)
    out = await zuro.make_practice_set(REQ, ctx())
    # The tool answers before the set is built, so the call or reply can end.
    assert out["status"] == "started"
    assert out["step"] == zuro.PRACTICE_STEP
    await started.wait()
    assert server.got == []

    release.set()
    await background.drain()
    [sent] = server.got
    assert sent["chatId"] == 7 and sent["userId"] == "u-1"
    assert sent["title"] == "Practice set ready: lens formula"
    assert sent["body"] == "2 questions, ready to review and assign."
    assert sent["steps"] == ["Built a practice set"]
    assert sent["card"]["kind"] == "questions" and len(sent["card"]["items"]) == 1
    assert "#12 (mcq)" in sent["text"] and "Two on sign convention." in sent["text"]
    assert server.headers == [background.get_settings().internal_token]


async def _test_practice_set_survives_the_caller_going_away(monkeypatch, server):
    release = asyncio.Event()

    async def build(req, **_):
        await release.wait()
        return proposal()

    monkeypatch.setattr(zuro, "build_practice_set", build)

    async def reply():
        await zuro.make_practice_set(REQ, ctx())
        await asyncio.sleep(3600)  # the reply stream / voice call carries on...

    caller = asyncio.create_task(reply())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    caller.cancel()  # ...and the teacher hangs up.
    release.set()
    await background.drain()
    assert len(server.got) == 1


async def _test_a_failed_build_still_reaches_the_teacher(monkeypatch, server):
    async def build(req, **_):
        raise AgentOutputError("the reviewer answered in the wrong shape")

    monkeypatch.setattr(zuro, "build_practice_set", build)
    await zuro.make_practice_set(REQ, ctx())
    await background.drain()
    [sent] = server.got
    assert sent["title"] == "Practice set on lens formula didn't finish"
    assert "wrong shape" in sent["text"]
    assert "card" not in sent


async def _test_without_a_chat_the_set_is_built_inline(monkeypatch, server):
    async def build(req, **_):
        return proposal()

    monkeypatch.setattr(zuro, "build_practice_set", build)
    out = await zuro.make_practice_set(REQ, ctx(chat_id=None))
    assert out["topic"] == "lens formula" and len(out["questions"]) == 2
    assert background.running() == 0 and server.got == []


async def _test_post_result_retries_server_errors_only(server):
    server.statuses = [503, 201]
    assert await background.post_result(chat_id="3", user_id="u", text="hi")
    assert len(server.got) == 2

    server.got.clear()
    server.statuses = [404]  # the chat was deleted: give up at once
    assert not await background.post_result(chat_id="3", user_id="u", text="hi")
    assert len(server.got) == 1

    assert not await background.post_result(chat_id="", user_id="u", text="hi")


def test_practice_text_with_nothing_found():
    p = PracticeProposal(topic="optics", warnings=["No bank has optics questions."])
    assert zuro.practice_text(p) == (
        "I couldn't find questions for a practice set on optics. No bank has optics questions."
    )
    assert zuro.practice_body(p) == "No questions matched. Open the chat for details."


def test_chat_state_carries_the_chat_id():
    assert zuro.chat_state([], "9")[background.CHAT_ID] == "9"
    assert background.CHAT_ID not in zuro.chat_state([])


def test_a_started_job_shows_as_a_background_step():
    done = Event(
        author="zuro_live",
        content=types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        name="make_practice_set",
                        response={"status": "started", "step": zuro.PRACTICE_STEP},
                    )
                )
            ],
        ),
    )
    assert live.event_messages(done) == [{"type": "step", "text": zuro.PRACTICE_STEP}]


def test_practice_set_runs_in_the_background(monkeypatch, server):
    asyncio.run(_test_practice_set_runs_in_the_background(monkeypatch, server))


def test_practice_set_survives_the_caller_going_away(monkeypatch, server):
    asyncio.run(_test_practice_set_survives_the_caller_going_away(monkeypatch, server))


def test_a_failed_build_still_reaches_the_teacher(monkeypatch, server):
    asyncio.run(_test_a_failed_build_still_reaches_the_teacher(monkeypatch, server))


def test_without_a_chat_the_set_is_built_inline(monkeypatch, server):
    asyncio.run(_test_without_a_chat_the_set_is_built_inline(monkeypatch, server))


def test_post_result_retries_server_errors_only(server):
    asyncio.run(_test_post_result_retries_server_errors_only(server))

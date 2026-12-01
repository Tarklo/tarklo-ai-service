import json

import pytest
from fastapi.testclient import TestClient
from google.adk.events.event import Event
from google.adk.events.event_actions import EventActions
from google.genai import types
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.graphs import zuro as zuro_graph
from app.main import app
from app.runtime import live, pending
from app.tools.confirm import PENDING
from app.tools.server import USER_TOKEN

AUDIO_OUT = b"\x01\x02" * 50


def audio_event() -> Event:
    blob = types.Blob(mime_type="audio/pcm;rate=24000", data=AUDIO_OUT)
    return Event(
        author="zuro_live",
        content=types.Content(role="model", parts=[types.Part(inline_data=blob)]),
    )


def test_event_messages_mapping():
    ev = Event(
        author="zuro_live",
        input_transcription=types.Transcription(text="remind 9B", finished=True),
        output_transcription=types.Transcription(text="Shall I", finished=False),
        interrupted=True,
        turn_complete=True,
    )
    assert live.event_messages(ev) == [
        {"type": "transcript_in", "text": "remind 9B", "final": True},
        {"type": "transcript_out", "text": "Shall I", "final": False},
        {"type": "interrupted"},
        {"type": "turn_complete"},
    ]
    assert live.event_messages(audio_event()) == [AUDIO_OUT]


def test_event_messages_tools():
    call = types.Part(function_call=types.FunctionCall(name="add_step", args={"text": "Looked"}))
    resp = types.Part(
        function_response=types.FunctionResponse(
            name="remind_assignment",
            response={"status": "needs_confirmation", "action_id": "a1", "read_back": "Remind?"},
        )
    )
    ev1 = Event(author="z", content=types.Content(role="model", parts=[call]))
    ev2 = Event(author="z", content=types.Content(role="user", parts=[resp]))
    assert live.event_messages(ev1) == [{"type": "step", "text": "Looked"}]
    assert live.event_messages(ev2) == [
        {"type": "needs_confirmation", "actionId": "a1", "readBack": "Remind?"}
    ]


def _event(role: str, *parts: types.Part) -> Event:
    return Event(author="z", content=types.Content(role=role, parts=list(parts)))


def test_a_slow_tool_says_it_is_working_and_its_step_comes_when_it_returns():
    start = _event(
        "model", types.Part(function_call=types.FunctionCall(name="make_practice_set", args={}))
    )
    assert live.event_messages(start) == [{"type": "working", "tool": "make_practice_set"}]

    done = _event(
        "user",
        types.Part(
            function_response=types.FunctionResponse(
                name="make_practice_set", response={"questions": []}
            )
        ),
    )
    assert live.event_messages(done) == [{"type": "step", "text": "Built a practice set"}]

    items = [
        {
            "number": 1,
            "text": "V = I × R. Find V.",
            "points": 1,
            "difficulty": "easy",
            "type": "nat",
        }
    ]
    with_card = _event(
        "user",
        types.Part(
            function_response=types.FunctionResponse(
                name="make_practice_set",
                response={"questions": [], "card": {"kind": "questions", "items": items}},
            )
        ),
    )
    assert live.event_messages(with_card) == [
        {"type": "step", "text": "Built a practice set"},
        {"type": "card", "kind": "questions", "items": items},
    ]


def test_an_add_step_in_the_same_turn_as_a_slow_tool_is_not_sent_early():
    # The model announcing "Built a practice set" before it is built was the premature tick.
    both = _event(
        "model",
        types.Part(
            function_call=types.FunctionCall(name="add_step", args={"text": "Built a practice set"})
        ),
        types.Part(function_call=types.FunctionCall(name="make_practice_set", args={})),
    )
    assert live.event_messages(both) == [{"type": "working", "tool": "make_practice_set"}]

    later = _event(
        "model",
        types.Part(
            function_call=types.FunctionCall(name="add_step", args={"text": "Picked 8 questions"})
        ),
    )
    assert live.event_messages(later) == [{"type": "step", "text": "Picked 8 questions"}]


def test_quick_lookups_keep_their_step_at_the_call():
    ev = _event("model", types.Part(function_call=types.FunctionCall(name="list_classes", args={})))
    assert live.event_messages(ev) == [{"type": "step", "text": "Looked up your classes"}]


def test_live_run_config_is_audio_with_transcripts():
    cfg = live.live_run_config()
    assert cfg.response_modalities == [types.Modality.AUDIO]
    assert cfg.input_audio_transcription is not None
    assert cfg.output_audio_transcription is not None


class FakeLiveRunner:
    """Reads the queue like run_live does and answers each request with scripted events."""

    def __init__(self):
        self.received = []
        self.session_state = None

    async def run_live(self, *, user_id, session_id, live_request_queue, run_config):
        from app.runtime.runner import APP_NAME, sessions

        session = await sessions.get_session(
            app_name=APP_NAME, user_id=user_id, session_id=session_id
        )
        self.session_state = dict(session.state)
        # A read-back made during this session, persisted the way tool state changes are.
        delta = EventActions(state_delta={PENDING: {"abc": "Remind everyone."}})
        await sessions.append_event(session, Event(author="zuro_live", actions=delta))
        while True:
            req = await live_request_queue.get()
            if req.close:
                return
            self.received.append(req)
            if req.blob:
                yield Event(
                    author="zuro_live",
                    input_transcription=types.Transcription(text="hello", finished=True),
                )
                yield audio_event()
            if req.content:
                yield Event(author="zuro_live", turn_complete=True)


@pytest.fixture
def fake_runner(monkeypatch):
    runner = FakeLiveRunner()
    monkeypatch.setattr(live, "runner_for", lambda node: runner)
    monkeypatch.setattr(zuro_graph, "zuro_live_agent", lambda: object())
    return runner


def test_bridge_round_trip(fake_runner):
    client = TestClient(app)
    headers = {"x-user-token": "jwt-teacher"}
    with client.websocket_connect("/v1/zuro/live?chatId=42&userId=t1", headers=headers) as ws:
        ws.send_bytes(b"\x00\x01" * 160)
        assert json.loads(ws.receive_text()) == {
            "type": "transcript_in",
            "text": "hello",
            "final": True,
        }
        assert ws.receive_bytes() == AUDIO_OUT
        ws.send_text(json.dumps({"type": "text", "text": "yes"}))
        assert json.loads(ws.receive_text()) == {"type": "turn_complete"}
        ws.send_text(json.dumps({"type": "end"}))

    blob = fake_runner.received[0].blob
    assert blob.mime_type == "audio/pcm;rate=16000"
    assert blob.data == b"\x00\x01" * 160
    assert fake_runner.received[1].content.parts[0].text == "yes"
    assert fake_runner.session_state[USER_TOKEN] == "jwt-teacher"
    assert "today" in fake_runner.session_state
    # Read-backs from the voice session survive for the next turn in this chat.
    assert pending.load("zuro:42") == {"abc": "Remind everyone."}


def test_live_rejects_bad_internal_token(fake_runner, monkeypatch):
    from app.routers import zuro as zuro_router

    monkeypatch.setattr(
        zuro_router, "get_settings", lambda: Settings(env="production", internal_token="s")
    )
    client = TestClient(app)
    url = "/v1/zuro/live?chatId=1&userId=t"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(url, headers={"x-internal-token": "bad"}) as ws:
            ws.receive_text()
    with client.websocket_connect(url, headers={"x-internal-token": "s"}) as ws:
        ws.send_text(json.dumps({"type": "end"}))


def test_live_reports_missing_model_setup(monkeypatch):
    from app.providers.specs import ProviderError

    def boom():
        raise ProviderError("GOOGLE_API_KEY is required for Gemini on the studio backend")

    monkeypatch.setattr(zuro_graph, "zuro_live_agent", boom)
    client = TestClient(app)
    with client.websocket_connect("/v1/zuro/live?chatId=1&userId=t") as ws:
        msg = json.loads(ws.receive_text())
    assert msg["type"] == "error" and msg["code"] == "ai_unavailable"


# ---- Notes from background work during an open call ----


class FakeQueue:
    def __init__(self):
        self.sent = []

    def send_content(self, content):
        self.sent.append(content.parts[0].text)


def _turn_complete() -> Event:
    return Event(author="zuro_live", turn_complete=True)


def _zuro_speaking() -> Event:
    return Event(
        author="zuro_live", output_transcription=types.Transcription(text="Haan", finished=False)
    )


def test_announce_without_an_open_call_does_nothing():
    assert live.announce("zuro:nobody", "ready") is False


def test_a_note_goes_out_at_once_when_zuro_is_free():
    q = FakeQueue()
    slot = live.LiveSlot(q)
    slot.note("The practice set is ready.")
    assert q.sent == [live.NOTE_PREFIX + "The practice set is ready."]


def test_a_note_waits_while_zuro_is_speaking_and_goes_once():
    q = FakeQueue()
    slot = live.LiveSlot(q)
    slot.observe(_zuro_speaking())
    slot.note("Ready.")
    assert q.sent == []
    slot.observe(_turn_complete())
    assert q.sent == [live.NOTE_PREFIX + "Ready."]
    slot.observe(_turn_complete())  # Zuro's answer to the note: nothing more to send
    assert len(q.sent) == 1


def test_a_note_waits_for_the_teacher_to_pause(monkeypatch):
    import asyncio

    monkeypatch.setattr(live, "HEARD_GAP_S", 0.05)

    async def run():
        q = FakeQueue()
        slot = live.LiveSlot(q)
        slot.observe(
            Event(
                author="zuro_live",
                input_transcription=types.Transcription(text="aur", finished=False),
            )
        )
        slot.note("Ready.")
        assert q.sent == []  # the teacher is still talking
        await asyncio.sleep(0.1)
        assert q.sent == [live.NOTE_PREFIX + "Ready."]
        slot.close()

    asyncio.run(run())


def test_an_open_call_hears_the_note_and_forgets_the_chat_when_it_ends(fake_runner):
    client = TestClient(app)
    headers = {"x-user-token": "jwt-teacher"}
    with client.websocket_connect("/v1/zuro/live?chatId=43&userId=t1", headers=headers) as ws:
        ws.send_text(json.dumps({"type": "text", "text": "hi"}))
        assert json.loads(ws.receive_text()) == {"type": "turn_complete"}
        assert live.announce("zuro:43", "The practice set is ready.") is True
        # The fake model answers the note with a turn of its own.
        assert json.loads(ws.receive_text()) == {"type": "turn_complete"}
        ws.send_text(json.dumps({"type": "end"}))
    assert fake_runner.received[-1].content.parts[0].text == (
        live.NOTE_PREFIX + "The practice set is ready."
    )
    assert live.announce("zuro:43", "late") is False

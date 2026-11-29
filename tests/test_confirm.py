from app.runtime import pending
from app.tools.confirm import PENDING, action_id, gate


def test_unconfirmed_returns_read_back_and_records():
    state: dict = {}
    r = gate(state, "remind", {"id": 1}, "Remind everyone.", confirmed=False)
    assert r["status"] == "needs_confirmation"
    assert r["read_back"] == "Remind everyone."
    assert state[PENDING] == {r["action_id"]: "Remind everyone."}


def test_confirmed_without_proposal_is_refused():
    r = gate({}, "remind", {"id": 1}, "x", confirmed=True)
    assert r["status"] == "refused"


def test_confirmed_must_match_arguments():
    state: dict = {}
    gate(state, "remind", {"id": 1}, "x", confirmed=False)
    assert gate(state, "remind", {"id": 2}, "x", confirmed=True)["status"] == "refused"
    assert gate(state, "remind", {"id": 1}, "x", confirmed=True) is None
    # Used up: a second confirmed call needs a new read-back.
    assert gate(state, "remind", {"id": 1}, "x", confirmed=True)["status"] == "refused"


def test_action_id_ignores_key_order():
    assert action_id("a", {"x": 1, "y": 2}) == action_id("a", {"y": 2, "x": 1})


def test_pending_store_round_trip():
    pending.save("zuro:1", {"abc": "read"})
    assert pending.load("zuro:1") == {"abc": "read"}
    pending.save("zuro:1", {})
    assert pending.load("zuro:1") == {}

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app

BODY = {"chatId": "c1", "userId": "u1", "message": "hi"}


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def use_settings(**kw):
    app.dependency_overrides[get_settings] = lambda: Settings(**kw)


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_zuro_reply_streams_sse(client):
    use_settings(env="development", internal_token="")
    r = client.post("/v1/zuro/reply", json=BODY)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: done" in r.text


def test_rejects_wrong_token(client):
    use_settings(env="production", internal_token="secret")
    assert client.post("/v1/zuro/reply", json=BODY).status_code == 401
    ok = client.post("/v1/zuro/reply", json=BODY, headers={"X-Internal-Token": "secret"})
    assert ok.status_code == 200


def test_refuses_without_token_outside_development(client):
    use_settings(env="production", internal_token="")
    assert client.post("/v1/zuro/reply", json=BODY).status_code == 503

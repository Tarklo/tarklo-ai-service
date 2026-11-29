"""Tests run offline: every role uses the scripted fake model, and tarklo-server is faked."""

import os

# Before the app is imported: no real models, no .env surprises.
# Tests never read the developer's real .env (keys, model overrides).
from app.config import Settings  # noqa: E402

Settings.model_config["env_file"] = None

os.environ["TEXT_PROVIDER"] = "fake"
os.environ["TEXT_MODEL"] = "test"
os.environ["ENV"] = "development"
os.environ["INTERNAL_TOKEN"] = ""
for key in list(os.environ):
    if key.startswith("MODEL_"):
        del os.environ[key]

import json  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from typing import Any  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.providers.fake import FakeLlm  # noqa: E402
from app.runtime import pending, runner  # noqa: E402
from app.tools import server as server_mod  # noqa: E402


def _reset_caches() -> None:
    get_settings.cache_clear()
    runner._runners.clear()
    pending.clear()
    from app.agents import registry
    from app.graphs import pilo, practice, zuro

    registry.reset_cache()
    practice.reset_cache()
    zuro.reset_cache()
    pilo.pilo_workflow_cached.cache_clear()


@pytest.fixture(autouse=True)
def fresh():
    FakeLlm.reset()
    _reset_caches()
    yield
    FakeLlm.reset()
    _reset_caches()


@dataclass
class FakeServer:
    """Answers tarklo-server calls from `routes` ("GET /classes" -> JSON) and records them."""

    routes: dict[str, Any] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        body = json.loads(request.content) if request.content else None
        self.calls.append(
            {
                "method": request.method,
                "path": path,
                "params": dict(request.url.params),
                "body": body,
                "auth": request.headers.get("authorization"),
            }
        )
        key = f"{request.method} {path}"
        if key not in self.routes:
            return httpx.Response(404, json={"message": f"no fake for {key}"})
        return httpx.Response(200, json=self.routes[key])


@pytest.fixture
def fake_server(monkeypatch):
    fake = FakeServer()
    transport = httpx.MockTransport(fake.handler)
    monkeypatch.setattr(
        server_mod,
        "server_factory",
        lambda token: server_mod.TarkloServer(token, base_url="http://server", transport=transport),
    )
    return fake


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """'event: x\\ndata: {...}\\n\\n' blocks -> [(x, {...})]."""
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            out.append((lines["event"], json.loads(lines.get("data", "{}"))))
    return out

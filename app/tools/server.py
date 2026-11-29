"""Calls tarklo-server's public API as the signed-in user.

tarklo-server forwards the user's JWT in X-User-Token; the runtime puts it in session state
under USER_TOKEN, so the server's own role and ownership checks apply to every tool call.
The token never appears in a prompt.
"""

from typing import Any

import httpx

from app.config import get_settings

USER_TOKEN = "_user_token"


class ServerError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"tarklo-server {status}: {message}")
        self.status = status
        self.message = message


class TarkloServer:
    def __init__(self, token: str, base_url: str | None = None, transport=None):
        settings = get_settings()
        self._client = httpx.AsyncClient(
            base_url=f"{(base_url or settings.tarklo_server_url).rstrip('/')}/api/v1",
            headers={"Authorization": f"Bearer {token}"} if token else {},
            timeout=settings.server_timeout_s,
            transport=transport,
        )

    async def request(self, method: str, path: str, **kw: Any) -> Any:
        params = {k: v for k, v in (kw.pop("params", None) or {}).items() if v is not None}
        try:
            r = await self._client.request(method, path, params=params or None, **kw)
        except httpx.HTTPError as e:
            raise ServerError(0, f"unreachable: {e}") from e
        if r.status_code >= 400:
            try:
                msg = r.json().get("message") or r.text
            except ValueError:
                msg = r.text
            raise ServerError(r.status_code, msg)
        return r.json() if r.content else None

    async def get(self, path: str, **params: Any) -> Any:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, body: Any = None) -> Any:
        return await self.request("POST", path, json=body)

    async def put(self, path: str, body: Any = None) -> Any:
        return await self.request("PUT", path, json=body)

    async def aclose(self) -> None:
        await self._client.aclose()


# Tests swap this to point tools at a fake server.
server_factory = TarkloServer


def server_for(state: Any) -> TarkloServer:
    return server_factory(state.get(USER_TOKEN, ""))


async def call(state: Any, method: str, path: str, **kw: Any) -> Any:
    """One server call for a tool. Errors come back as {"error": ...} so the model can explain."""
    server = server_for(state)
    try:
        return await server.request(method, path, **kw)
    except ServerError as e:
        return {"error": e.message, "status": e.status}
    finally:
        await server.aclose()

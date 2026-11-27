# tarklo-ai-service

Python + FastAPI service that writes Zuro (teacher) and Pilo (student) replies for `tarklo-server`.
Only `tarklo-server` calls it; the frontend never does.

## How the server talks to it

- **REST + JSON**, described by the OpenAPI spec FastAPI generates (`make openapi` → `openapi.json`).
  Point `oapi-codegen` at that file to get a typed Go client in `tarklo-server`.
- **Chat replies stream as Server-Sent Events** (`event: token`, then `event: done`).
- **Every `/v1` call carries `X-Internal-Token`**, the shared `INTERNAL_TOKEN`. In development an empty
  token turns the check off; anywhere else the service refuses requests until it is set.
- Long jobs (question generation, batch marking) should go through the queue, not a held-open request.

## Run

```bash
cp .env.example .env
make install
make dev        # http://localhost:8090, docs at /docs
make test
make lint
```

## Layout

```
app/main.py        App factory, router wiring
app/config.py      Settings from env / .env
app/auth.py        X-Internal-Token check
app/routers/       One module per area (health, zuro, ...)
scripts/           export_openapi.py
tests/
```

`/v1/zuro/reply` is a stub that streams a placeholder; the model call is not wired up yet.

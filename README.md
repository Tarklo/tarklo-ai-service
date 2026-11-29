# tarklo-ai-service

Python + FastAPI + [Google ADK](https://adk.dev) service that runs Tarklo's AI: Zuro (the
teacher's agent, by text and by voice on Gemini Live), Pilo (the student's study helper), the
practice-set builder and ten standalone agents. Only `tarklo-server` calls it; the app never does.

## Run

```bash
cp .env.example .env      # then set at least GOOGLE_API_KEY
make install
make dev                  # http://localhost:8090, docs at /docs (development only)
make dev-offline          # no keys: every model is a scripted fake that echoes messages
make test
make lint
make graphs               # docs/graphs/*.dot, plus .svg/.png with Graphviz installed
make openapi              # openapi.json for tarklo-server's Go client
```

## Models and providers

**Text models are configurable; Live voice is fixed to Gemini Live**, the only provider with a
live two-way audio model.

- `TEXT_PROVIDER` picks the provider for every agent: `gemini`, `anthropic`, `openai` or `sarvam`.
  `TEXT_MODEL` picks the model; leave it empty for the provider's default (OpenAI has none).
- `MODEL_<ROLE>=provider:model` overrides one agent, e.g. `MODEL_MARKING=anthropic:claude-opus-5-5`.

| `TEXT_PROVIDER` | Default `TEXT_MODEL` | Key | Built with |
|---|---|---|---|
| `gemini` | `gemini-3.8-flash` | `GOOGLE_API_KEY` (studio) or Google Cloud credentials (vertex) | ADK `Gemini` |
| `anthropic` | `claude-opus-5-5` | `ANTHROPIC_API_KEY` | ADK `AnthropicLlm` |
| `openai` | none, set `TEXT_MODEL` | `OPENAI_API_KEY` | ADK `LiteLlm` (`openai/<model>`) |
| `sarvam` | `sarvam-105b-conversations` | `SARVAM_API_KEY` | ADK `LiteLlm` (`sarvam/<model>`) |
| `fake` (tests, offline) | `echo` | none | `app/providers/fake.py` |

Roles: `variants`, `splitter`, `marking`, `extractor`, `doubt_reply`, `doubt_groups`,
`report_narrator`, `notes`, `mistakes`, `attendance`, `zuro`, `practice_planner`,
`practice_generator`, `practice_verifier`, `practice_reviewer`, `pilo_intake`, `pilo_tutor`,
`pilo_guard`, `pilo_escalation`.

- **Live (always Gemini):** `LIVE_MODEL`, `LIVE_VOICE`, `LIVE_LANGUAGE`, `LIVE_BACKEND`.
- **Gemini backends:** text (`TEXT_GEMINI_BACKEND`) and Live (`LIVE_BACKEND`) each choose
  `studio` (AI Studio key) or `vertex` (Vertex AI, `GOOGLE_CLOUD_PROJECT` +
  `GOOGLE_CLOUD_LOCATION`), so text can run on the key while the Live demo runs on Vertex.
- **Startup:** every role's model is checked. Outside development a missing key or bad spec
  stops the service; tool roles on Sarvam and vision roles on text-only models log a warning.

See `.env.example` for every setting.

## Layout

```
app/
  main.py            app factory, routers, startup model check
  config.py          settings (env / .env)
  providers/         "provider:model" → ADK model; text per role, Live (Gemini only); fake model
  prompts/           one Markdown prompt per agent (see below)
  agents/            the 10 standalone agents: Input/Output models + build(); registry.run_agent
  graphs/
    zuro.py          Zuro supervisor (text) and zuro_live (Gemini Live): same tools
    practice.py      practice-set workflow
    pilo.py          Pilo tutor workflow
  tools/             tarklo-server client, teacher tools (confirm-gated writes), bank lookups,
                     Pilo lookups, safe arithmetic, add_step/show_card
  runtime/           runner (per-request sessions), SSE event stream, live WebSocket bridge,
                     pending confirmations per chat
  routers/           health, zuro, pilo, agents, practice
scripts/             export_openapi.py, export_graphs.py
docs/                streaming.md (the contract), graphs/
```

## Prompts

Prompts live in `app/prompts/<group>/<name>.md`: `shared/` (house style, languages, safety),
`zuro/`, `pilo/`, `agents/`, `practice/`. Each file opens with an HTML comment naming its
purpose, inputs, output and the session-state keys it reads (`state: a, b`). The loader drops
the comment and pastes in `{{include shared/house_style}}`. `{key}` is filled by ADK from
session state, so a prompt may only use single braces for keys on its `state:` line; a test
enforces this.

## Endpoints

All `/v1` routes need `X-Internal-Token`; routes that act for a user also take `X-User-Token`
(the user's JWT, used to call tarklo-server's public API as them).

| Route | What it does |
|---|---|
| `POST /v1/zuro/reply` | Zuro's reply, streamed as SSE |
| `WS /v1/zuro/live` | Zuro by voice on Gemini Live |
| `POST /v1/pilo/reply` | Pilo's hint, streamed as SSE after the answer-leak guard approves it |
| `POST /v1/agents/<name>` | one standalone agent, JSON in and out: `variants`, `splitter`, `marking`, `extractor`, `doubt_reply`, `doubt_groups`, `report_narrator`, `notes`, `mistakes`, `attendance` |
| `POST /v1/practice-sets` | a practice-set proposal (nothing is saved) |
| `GET /healthz` | liveness |

The streaming and live protocols shared with tarklo-server and the app are in
[docs/streaming.md](docs/streaming.md):
- **SSE events:** `token`, `step`, `card`, `needs_confirmation`, `escalation`, `done`, `error`.
- **WebSocket:** PCM16 audio both ways (16 kHz in, 24 kHz out), with JSON frames for
  transcripts, steps, cards, confirmations, interruptions and turn ends.

Zuro writes (create assignment, release, remind, attendance, student note) are confirm-gated.
The first call returns a read-back (`needs_confirmation`). The write runs only when a later
call in the same chat repeats the exact arguments with `confirmed=true`. Pending read-backs are
kept in process for 30 minutes, so run one replica, or move `app/runtime/pending.py` to Redis.

## Graphs

`make graphs` renders the Zuro supervisor, the practice-set workflow and the Pilo workflow to
`docs/graphs/`, using ADK's own graph serializer. The `.dot` files are always written. SVG and
PNG need the Graphviz binary: `sudo apt install graphviz` (or `brew install graphviz`).

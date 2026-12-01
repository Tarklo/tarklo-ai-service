# Streaming contract: ai-service → tarklo-server → app

Only tarklo-server calls the ai-service. The app talks to tarklo-server, which stores chats and
relays the stream. All three layers use the same event names.

## Headers (server → ai-service)

| Header | Value |
|---|---|
| `X-Internal-Token` | the shared `INTERNAL_TOKEN` (`AI_SERVICE_TOKEN` on the server) |
| `X-User-Token` | the signed-in user's JWT, exactly as the app sent it to the server. Tools call tarklo-server's public API with it. |

## Text replies (Server-Sent Events)

`POST /v1/zuro/reply` and `POST /v1/pilo/reply` answer `text/event-stream`. Each event is
`event: <name>\ndata: <one JSON line>\n\n`.

### Request bodies

```jsonc
// POST /v1/zuro/reply
{
  "chatId": "42",
  "userId": "7",
  "history": [{"role": "teacher" | "zuro", "text": "..."}],   // oldest first, without `message`
  "message": "make a 5 question test on refraction for 9B",
  "context": [{"kind": "class" | "student" | "assignment" | "document", "id": "3", "label": "9B"}]
}

// POST /v1/pilo/reply
{
  "chatId": "42",
  "userId": "15",
  "history": [{"role": "student" | "pilo", "text": "..."}],
  "message": "I don't get step 2",
  "assignmentId": 12,           // optional: the question the student is on
  "questionId": 88,             // optional
  "attachments": [{"mimeType": "image/png", "data": "<base64>"}]   // optional photo of working
}
```

### Events

| Event | Data | Sent by | Meaning |
|---|---|---|---|
| `message` | the stored user `ChatMessage` | server only, first | the user's message as saved (with its id) |
| `token` | `{"text"}` | ai-service | the next chunk of the reply; append it |
| `step` | `{"text"}` | ai-service | one thing the agent did, for "How Zuro did it" |
| `card` | `{"kind": "questions" \| "students" \| "plan", "items": [...]}` | ai-service | the result card (shapes in api/zuro/schemas.yaml `ChatCard`) |
| `needs_confirmation` | `{"actionId", "readBack"}` | ai-service (Zuro) | a write waiting for the teacher's yes; show the read-back card. Confirm = send "yes" as the next message. |
| `escalation` | `{"summary"}` | ai-service (Pilo) | Pilo suggests sending this to the teacher; the app asks the student, the server creates the Doubt |
| `done` | ai-service: `{"text", "steps", "card", "sources", "escalation"}`; server: the saved reply `ChatMessage` | both | the reply is complete. The server saves the ai-service `done` and sends its own `done` with the saved row. |
| `error` | `{"code", "message"}` | both | `ai_unavailable`: the model or ai-service can't answer (app shows ZuroNotConnected / PiloNotConnected). `internal`: anything else. The stream ends after it. |

Rules:
- Every event is flushed as soon as it is written. Nothing buffers a whole reply.
- Responses set `Cache-Control: no-cache` and `X-Accel-Buffering: no` so proxies don't buffer.
- The server sends a `: ping` comment line every 15 s while waiting.
- Pilo's tokens only start after its answer-leak guard has approved the hint.

## Live voice (WebSocket)

`WS /v1/zuro/live?chatId=42&userId=7` with the same two headers.
The server exposes `GET /api/v1/zuro/live?chatId=42` to the app (JWT in the
`Sec-WebSocket-Protocol` header as `bearer.<jwt>`, since browsers can't set headers) and copies
frames both ways.

Client → service:
- binary frame: raw PCM16 little-endian mono audio, 16 kHz
- text frame `{"type": "text", "text": "..."}`: a typed turn (e.g. "yes" from the Confirm button)
- text frame `{"type": "end"}`: close the session

Service → client:
- binary frame: raw PCM16 little-endian mono audio, 24 kHz
- text frames:
  - `{"type": "transcript_in", "text", "final": bool}`: what the teacher said
  - `{"type": "transcript_out", "text", "final": bool}`: what Zuro is saying
  - `{"type": "transcript_out", "final": true}` carries the whole utterance: it repeats what the partial
    fragments already said, so a client replaces the open line with it instead of appending
  - `{"type": "step", "text"}`, `{"type": "card", "kind", "items"}`. A slow tool's step ("Built a
    practice set") is sent when the tool returns, not when it starts
  - `{"type": "working", "tool"}`: a slow tool (`make_practice_set`, the specialist agents) has started
    and the voice goes quiet until it returns. Clear it on the next step, card, needs_confirmation,
    transcript_out, interrupted, error or turn_complete. Live only; never in the text stream
  - `{"type": "needs_confirmation", "actionId", "readBack"}` (text chat only now; see below)
  - `{"type": "proposal", "actionId", "action", "args", "readBack"}`: in a call nothing is ever
    changed. A write tool returns status "proposed" and Zuro says it's waiting for approval in the
    chat after the call. tarklo-server saves each proposal as a Zuro message with an `approval`
    card; the teacher approves or rejects it there (`POST /zuro/chats/{chatId}/approvals/{actionId}`),
    and approving runs exactly that action through `POST /v1/zuro/actions/run`, with no model.
  - `{"type": "interrupted"}`: stop playback now (the teacher barged in)
  - `{"type": "turn_complete"}`: Zuro finished this turn
  - `{"type": "error", "code", "message"}`

## Background work (practice sets)

`make_practice_set` takes about a minute, so in a stored chat (text or voice) it does not hold the
reply or the call open. The tool returns `{"status": "started", "step": "Building a practice set in
the background", ...}` at once; the stream shows that as a `step`, and Zuro tells the teacher the set
will arrive in the chat and the bell. The job runs detached in this process
(`app/runtime/background.py`), so it carries on after the reply ends, the call is hung up or the page
is closed.

When it finishes (or fails) the ai-service posts the result to tarklo-server:

```
POST {TARKLO_SERVER_URL}/api/v1/internal/zuro/results
X-Internal-Token: <INTERNAL_TOKEN>
{"chatId": 7, "userId": "<uuid>", "text": "Your practice set on ... is ready: ...",
 "steps": ["Built a practice set"], "card": {"kind": "questions", "items": [...]},
 "title": "Practice set ready: lens formula", "body": "5 questions, ready to review and assign."}
```

tarklo-server saves it as a Zuro message in that chat (only if the chat is the user's) and puts a
`zuro` notification in the bell linking to `/zuro?chat=7`. The app's bell follows
`GET /api/v1/notifications/stream` (Server-Sent Events, one `notifications` event with
`{"unread", "latestId"}` whenever either changes), so it updates without a reload. The message text
lists the bank question ids ("From your banks: #12 (mcq), ..."), because later turns see only the
chat's text and need them to create the assignment, which still goes through the read-back and yes.

If the teacher is still in a voice call for that chat when the job finishes, Zuro also says so
out loud: the job hands a note to the open call (`app/runtime/live.py` `announce`), which waits
until Zuro has finished its sentence and the teacher has paused (1.5 s) and then sends it to the
model as a message starting "[Background result, not the teacher]". If the call has ended, only
the bell tells them. Open calls are tracked per process (one uvicorn worker).

Jobs live in memory: restarting the ai-service loses any still running. A request with no stored
chat (the bare `/v1/practice-sets` API) still builds inline and returns the proposal.

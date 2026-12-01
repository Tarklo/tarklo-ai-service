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
  - `{"type": "needs_confirmation", "actionId", "readBack"}`
  - `{"type": "interrupted"}`: stop playback now (the teacher barged in)
  - `{"type": "turn_complete"}`: Zuro finished this turn
  - `{"type": "error", "code", "message"}`

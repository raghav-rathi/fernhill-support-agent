# WebSocket protocol

Two WebSockets and `/health` are all the backend serves. The page in `frontend/` is one client of the sockets, and `backend/src/supportagent/cli/ws_chat.py` is another, in a terminal.

One socket per client, at `/ws`. The client speaks first.

| Client sends | For |
|---|---|
| `hello` | Opens a new session or resumes one. Carries the last event number the client saw, and the browser's workspace key, which puts a new conversation into that workspace. |
| `user.message` | Starts a turn. Carries an ID of the client's choosing, which `turn.started` or a refusal hands back. |
| `turn.retry` | Resumes a failed or stopped turn |
| `turn.cancel` | Stops the running turn |
| `trace.get` | Asks for the prompt traces of one turn of this session |
| `passage.get` | Asks for the text of a passage that a search of this session returned to the model |
| `fault.inject` | Queues a simulated failure, when the server allows it |
| `voice.start`, `voice.stop` | Turns voice on or off for this connection. `voice.start` says whether the browser got echo cancellation, and carries an ID for the attempt. `voice.started`, the `voice.stopped` that ends it and a refusal all name that ID, so a page that stops and starts again quickly knows which is which. |
| binary frames | Microphone audio while voice is on: mono PCM16 at 16 kHz, 80 ms a frame. Without voice they are dropped. |
| `voice.playhead` | How much of the reply's audio has been played, a few times a second and after every pause, flush and end of audio. Names the last flush the page has acted on. |
| `voice.interrupt` | The visitor pressed Stop, with the playhead at that moment and the number of the last flush the page had acted on when it was pressed. Until a flush with a higher number arrives the page plays nothing it receives: those are pieces of the reply that was stopped. If the server has sent such a flush already, the reply is cut, and the Stop stops nothing that came after it. |
| `keys.set` | On a server where visitors bring their own keys: a provider from the server's list, its API key, the agent and judge models if not the provider's suggestions, and a Deepgram key for voice if wanted. The server checks them and answers `keys.status`. |
| `keys.clear` | Forgets the conversation's keys, and stops its turn and its voice |

The server answers with events. Those that belong to the conversation carry a sequence number and are stored:

- session: `session.ready`, `session.caught_up`, `session.state`, `error`
- turn: `turn.started`, `turn.finished`, `turn.failed`, `turn.interrupted`
- model: `llm.started`, `llm.delta`, `llm.reset`, `llm.retry`, `llm.fallback`, `llm.finished`
- tools: `tool.started`, `tool.retry`, `tool.error`, `tool.finished`
- guardrails: `retrieval.result`, `guardrail.verdict`, `answer.retracted`, `escalation.created`
- reply: `answer.drafted` when a step is known to be the answer, then `assistant.message`, always after the verdict
- from the service desk: `case.updated`, when a person replied, took the ticket, changed its status or approved a refund. It belongs to no turn.
- speech, stored: `speech.heard` and `speech.spoken` with timings and cost for a spoken turn, `speech.spoken` marked `filler` for "one moment" and counted under the turn it filled, `voice.usage` for listening time no turn accounts for
- on request: `trace.list`, `passage.detail`
- keys, not stored: `keys.status` goes to every window of the conversation when keys are taken or forgotten, with what the conversation now runs on. Keys that are turned down get a `keys.status` with the reasons, to the window that sent them. No event carries a key.
- voice, to the connection with the microphone only and not stored: `voice.started`, `voice.stopped`, `voice.state`, `stt.partial`, `voice.playback` with pause, resume or flush, and the reply's audio as binary frames at 24 kHz. Flushes are numbered. A flush arrives in order with the audio. A pause or a resume may overtake audio that is still queued.

`turn.finished` says what the customer waited for: the first sign of work, the first text of the answer that stood, and the approved answer. Prompt traces are stored and not streamed. An `error` that answers a `passage.get` names the passage. `session.ready` says whether the server runs on visitors' keys, which providers it offers, and what the conversation's keys are. A `turn.failed` carries the HTTP status of the provider's last refusal, so a page can tell a refused key from an outage.

`llm.finished` says three things about a call that are not usage: how long before its turn it was started, for a spoken turn's first call. That it was started for a turn that never came, in which case it has no turn and is stored for the budget. And that its turn was stopped while it ran, in which case its cost is unknown. It also says when the request went out twice.

Close codes from 4000 to 4005 tell the client why the server closed: it fell behind, it idled, the address started too many conversations, the server is full, too many connections are open, or the conversation has expired.

The desk has a socket of its own, at `/desk`, under the same origin check and limits. It says `desk.hello` with the workspace key and a display name, and then `desk.open`, `desk.assign`, `desk.status`, `desk.priority`, `desk.note`, `desk.reply` and `desk.refund`, each naming a ticket by its key. The server sends `desk.ready` with the workspace's tickets and figures, `desk.ticket` whenever one is new or has changed, `desk.detail` with a full case, and `desk.error` with a reason when it turns something down.

`frontend/src/lib/protocol.ts` holds the TypeScript types for both sockets. `python -m supportagent.cli.gen_types` writes that file from the pydantic models in `events.py`, `api/protocol.py` and `desk/models.py`, and a test fails when it is stale.

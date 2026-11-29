# Fernhill Support Agent

An open-source AI customer support agent for chat and voice. It answers from your help center and shows its sources. It checks who it is talking to before it touches an account. It chains tool calls with the business rules in code, where no prompt can talk it out of them. What it cannot settle goes to a person on a built-in service desk, with a record of what it tried.

[![CI](https://github.com/raghav-rathi/fernhill-support-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/raghav-rathi/fernhill-support-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-black.svg)](LICENSE)

**[Try the live demo](https://fernhill-support.vercel.app)** · [Watch the walkthrough](https://github.com/raghav-rathi/fernhill-support-agent/releases/latest) · [Integration guide](docs/INTEGRATION.md) · [Architecture](ARCHITECTURE.md)

![One message, four tool calls, one checked answer](docs/media/tool-chain.gif)

The clip is the deployed demo in real time. One message, four tool calls, and an answer that a second model checked before it stood.

The demo runs for Fernhill Workspace, an invented B2B SaaS company with a mock billing system. The project takes its name from it. To run the agent for your company you replace four things: the help center documents, the functions that talk to your customer systems, the policy constants and the name. The [integration guide](docs/INTEGRATION.md) goes through each one with file names. If you want a hand with that, see [Help with integration](#help-with-integration).

## What it does

| | |
|---|---|
| ![A grounding check takes an answer back](docs/media/guardrail.jpg) | ![A voice call, interrupted](docs/media/voice.jpg) |
| **Guardrails that are code.** A gate on the reranker's score decides whether a search answers, needs a check, needs identity first, or goes to a person. A second model on another provider checks every answer against the evidence. An answer that fails is taken back. | **Voice on the same session.** Speech to text, the same agent, text to speech. You can talk over a reply and it stops. Only what you heard stays in the conversation. An identity check done by voice holds for a typed question after it. |
| ![A ticket on the service desk](docs/media/desk.jpg) | ![The observability drawer](docs/media/trace.jpg) |
| **A service desk for the hand-off.** A ticket lands on the desk while the turn is still running, with a receipt of what the assistant did, read from stored events. A person can take it, approve a refund the assistant may not, and reply into the customer's conversation. | **Every turn leaves a trace.** Latency from the customer's side, tokens, estimated cost, a timeline of every model and tool call, retrieval scores, the grounding verdict and every prompt as it was sent, with PINs masked. |

- **Streaming chat that shows its work.** Each tool call is a row on the page while it runs and with its result once it is done. Answers cite the passage they came from. A refund shows a receipt taken from the tool's record, not from the model's words.
- **Seven tools, rules in code.** Identity check, account read, help center search limited to the customer's plan, refund, contact change, hand-off ticket, ticket status. Refund windows and limits are constants in [`crm/policy.py`](backend/src/supportagent/crm/policy.py), and the refund runs in one transaction that locks the customer row.
- **Failures you can see.** Retries with backoff, a fallback model on another provider, a failed turn that resumes from its last saved step, a reconnect that loses no event. A panel in the demo injects each failure on demand.
- **One event stream.** Every step of a turn is a typed, numbered event, stored in Postgres. The page is one reducer over that stream, so a reload replays the conversation and the drawer cannot disagree with the chat.

## Try it

Open **https://fernhill-support.vercel.app** and click **Check the policy, then refund**. Then try these.

1. Ask "Can I connect Fernhill to Microsoft Teams?". The help center has no answer, so the turn ends in a ticket.
2. Click **Voice**, ask about plans, and talk over the reply.
3. Click **Refund above the limit**, then **Desk** in the top bar. Take the ticket, approve the refund, send a reply, and go back to the conversation.

The page lists demo accounts under the message field. [docs/running.md](docs/running.md#a-five-minute-tour) has the full tour in nine steps.

## Quick start

You need [uv](https://docs.astral.sh/uv/), Docker, Node 20 or newer, and a key for [OpenRouter](https://openrouter.ai) or a local OpenAI-compatible server such as Ollama. So far it has only run on Linux.

```sh
git clone https://github.com/raghav-rathi/fernhill-support-agent.git
cd fernhill-support-agent
cp .env.example .env        # set POSTGRES_PASSWORD, the same password inside DATABASE_URL, and OPENROUTER_API_KEY
scripts/dev-db.sh up        # Postgres 17 with pgvector, on 127.0.0.1:54329

cd backend
uv sync
uv run python -m supportagent.cli.ingest      # applies the migrations, loads the help center
uv run python -m supportagent.cli.preflight   # says what is missing
uv run pytest -q                              # needs the database and no model
../scripts/dev-server.sh up                   # the backend, on 127.0.0.1:8787

cd ../frontend
npm install
npm run dev                                   # http://localhost:3000
```

Voice needs `DEEPGRAM_API_KEY`. [docs/running.md](docs/running.md) covers local models, the terminal clients, a scripted caller for voice, and running on a host.

## Make it yours

| What you replace | Where it is today |
|---|---|
| The help center | 16 Markdown documents in [`kb/`](kb), with a comment under a heading for sections that only some plans may see |
| Your customer systems | Six functions in [`crm/repo.py`](backend/src/supportagent/crm/repo.py) that the tools call. Today they read fixtures in Postgres. |
| Your rules | Refund windows, limits and the fields support may change, as constants in [`crm/policy.py`](backend/src/supportagent/crm/policy.py) |
| Your tools | [`agent/tools.py`](backend/src/supportagent/agent/tools.py). A new tool gets events, a timeout and retries from the guard around it. |
| The name and the wording | The prompts and the page. There is no single setting for it yet. |
| Models and keys | [`.env.example`](.env.example). Any OpenAI-compatible endpoint serves the agent and the judge. |
| The evals | 55 scripted conversations and 54 judge cases, written for the demo company |

The [integration guide](docs/INTEGRATION.md) has the steps, in the order I would do them, and a list of what to close before real customers use it.

## Help with integration

I built this, and I take on integration work: wiring the tools to your billing system or CRM, loading your help center and calibrating the gate on it, voice, and deployment.

- Open an [integration request](https://github.com/raghav-rathi/fernhill-support-agent/issues/new?template=integration-help.yml) and say what you run today.
- Ask in [Discussions](https://github.com/raghav-rathi/fernhill-support-agent/discussions) if it is a question more than a project.

If you would rather not describe your systems in public, say so in the request and leave a way to reach you.

## How it is built

```mermaid
flowchart LR
    C["Browser, terminal or your own client"] <-->|"WebSocket, numbered events and audio"| H["Session hub"]
    subgraph L["Agent loop, LangGraph"]
        B["begin"] --> A["agent"]
        A -->|"tool call"| T["tools"]
        T --> A
        A -->|"final answer"| K["check"]
        A -->|"step limit"| E["escalate"]
        T -->|"hand off"| E
        K -->|"unsupported"| E
    end
    H --> B
    T <--> P[("Postgres: customer data, pgvector, checkpoints, event log, tickets")]
    E --> D["Service desk"]
```

The backend is FastAPI with a LangGraph loop that makes one tool call per step. Postgres 17 holds everything: the help center in pgvector, the conversations, the numbered event log and the tickets. The page is Next.js. Speech runs on Deepgram, and models come through OpenRouter or any OpenAI-compatible endpoint.

Five decisions shape the rest. [ARCHITECTURE.md](ARCHITECTURE.md) gives the reasons and follows one turn through every part.

1. One pipeline, two clients. A typed message and a spoken one start the same kind of turn on the same session, behind the same guardrails.
2. The page is a fold over an event stream. Live step status, reconnecting without loss and the observability drawer are one mechanism.
3. A turn belongs to the session, not to the socket. It finishes and is stored when the browser has gone, and a lease in Postgres keeps a second instance off it.
4. The prompt asks, the code enforces. Identity, plan, refund limits, the scope gate and the grounding check are code.
5. Nothing is the answer before its check. Text streams as a draft. A spoken answer that rests on a tool waits for its verdict, because speech cannot be taken back.

### Chunking and retrieval

The chunker follows the heading tree. A chunk never crosses a heading, because sections can belong to different plans. It carries its heading path and the plans that may see it, and it is never cut inside a table, a numbered procedure or a code block. A table is kept as Markdown for display and spelled out row by row for search, which rerankers score higher. The 16 documents become 96 chunks.

A search is one embedding, one SQL statement and one rerank call. The SQL ranks chunks by vector distance and by full-text match and fuses the two by reciprocal rank, once among the chunks the customer's plan may see and once among the rest. The reranker's scores then put the search into one of five bands: answer, check, verify, restricted or escalate. There is no approximate index. At this size an exact scan takes a few milliseconds.

### Trade-offs

- A cascade of speech to text, the agent, and text to speech, in place of a speech-to-speech API. It keeps one conversation and one set of guardrails. It costs latency, which early model calls and a short "one moment" win back in part.
- A spoken answer that used a tool waits for its grounding check. That is slower than saying it at once and safer than taking words back.
- The judge is a second model on another provider. It costs a second call on every answer, and it is not perfectly steady. [docs/evals.md](docs/evals.md) says where it wavered.
- Limits per visitor are counted in one process. That is enough for one instance and wrong for several.

## What was measured

| Check | Result |
|---|---|
| Tests | 616 backend and 133 frontend pass in CI. They run the real graph, tools, database and retrieval against a scripted model. |
| Bake-off of six candidate models | Gemma 4 31B passed 164 of 165 scripted conversations with a median tool chain of 2.0 s, and is the agent model |
| 55 scripted conversations, once | 55 passed. The approved answer came after 2.4 s at the median and 7.4 s at the 95th percentile. |
| Grounding judge on 54 replies with known verdicts, once | No miss on 27 seeded errors and no false alarm on 27 correct replies |
| Retrieval with the hosted reranker | The right section is first for 69 of 74 answerable questions and in the top five for all 74 |
| Scope gate on 110 questions | 1 of 74 answerable questions escalated, 0 of 9 off-topic questions accepted |
| Voice, first sound after the caller stops, replies without a tool | 0.95 s at the median and 1.95 s at the 95th percentile, over 40 turns |
| Voice, playback paused after the caller speaks over a reply | 0.19 s, in 10 of 10 |
| Voice, an account number and PIN said with pauses, 20 clips | None cut into pieces. The right number reached the tool in 19. |

Read these with care. One author wrote the scenarios, the judge cases and the prompts, and the gate was tuned on the questions it is reported on. The voice figures come from scripted callers with synthetic speech. Nobody has tested voice with a person on loudspeakers yet. [docs/evals.md](docs/evals.md) has every figure, how to rerun it, and what it does not show.

## What it is not yet

- The service desk has no login. A key in the browser's storage scopes it. Put it behind your own sign-in before anyone real uses it.
- Limits per visitor and the desk's live updates live in one process's memory. One instance is fine. Several need them in Postgres or Redis.
- The customer data is fixtures. Nothing here talks to a real billing system until you connect one.
- The company name is written into the prompts and the page. Changing it is a search and replace, not a setting.
- Identity is an account number and a PIN typed or said in the conversation. A product would take the signed-in user from its own session.
- The speech models are English ones.

[docs/limits.md](docs/limits.md) has the full list.

## Documentation

- [docs/INTEGRATION.md](docs/INTEGRATION.md): running it for your own product
- [docs/running.md](docs/running.md): setup, models, terminal clients, hosting, demo accounts, the tour
- [docs/how-it-works.md](docs/how-it-works.md): the turn, the tools, the guardrails, failure handling, the page, the desk and voice in detail
- [docs/protocol.md](docs/protocol.md): the WebSocket messages, for writing your own client
- [docs/evals.md](docs/evals.md): the eval sets and every measured figure
- [docs/limits.md](docs/limits.md): known limits
- [ARCHITECTURE.md](ARCHITECTURE.md): how it is built and why, with diagrams

## Contributing and security

[CONTRIBUTING.md](CONTRIBUTING.md) says how to set up, what to run before a pull request, and what a change needs. Report a vulnerability in private, as [SECURITY.md](SECURITY.md) describes.

## License

[MIT](LICENSE). Use it, change it, ship it. The demo company, its customers and their data are invented.

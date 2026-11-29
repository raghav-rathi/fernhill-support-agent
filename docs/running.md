# Running it

How to run the agent on your machine, pick its models, talk to it in a terminal or a browser, and put it on a host. The demo accounts and a tour of the demo are at the end.

## Run it

You need [uv](https://docs.astral.sh/uv/), Docker, and an OpenAI-compatible chat endpoint. uv installs Python 3.12 by itself. So far this has only run on Linux.

```sh
git clone https://github.com/raghav-rathi/fernhill-support-agent.git
cd fernhill-support-agent
cp .env.example .env        # set POSTGRES_PASSWORD, and the same password inside DATABASE_URL
scripts/dev-db.sh up        # Postgres 17 with pgvector, on 127.0.0.1:54329
cd backend
uv sync
uv run python -m supportagent.cli.ingest      # applies the migrations, loads the help center
uv run python -m supportagent.cli.preflight   # says what is missing
uv run pytest -q
```

The tests need the database and no model. They run the real graph, tools and retrieval with a scripted model in place of an LLM. The first run downloads two small ONNX models for embedding and reranking.

Any Postgres with the `vector` extension works in place of the Docker script. Point `DATABASE_URL` at it.

### Pick a model

The agent and the judge each need a chat endpoint. There are two ways to give them one.

Through OpenRouter. Set `OPENROUTER_API_KEY`. The example file is filled in for this. Start with the check below. It reads each provider's recent uptime from OpenRouter's public listing, then sends one small request to every model and prints what came back.

```sh
uv run python -m supportagent.cli.gateway_check ../evals/candidates.hosted.json
```

Through a local server such as Ollama. Replace the `LLM__` and `JUDGE__` lines of `.env` with these, and leave `RERANK_MODEL` and the three `GATE_` lines out:

```sh
LLM__MODEL=qwen3.8:27b-q4_K_M
LLM__BASE_URL=http://127.0.0.1:11434/v1
LLM__API_KEY=ollama
LLM__EXTRA_BODY={"reasoning_effort":"none"}
JUDGE__MODEL=qwen3.8:27b-q4_K_M
JUDGE__BASE_URL=http://127.0.0.1:11434/v1
JUDGE__API_KEY=ollama
JUDGE__EXTRA_BODY={"reasoning_effort":"none"}
LLM_FIRST_TOKEN_TIMEOUT_S=120
LLM_TOTAL_TIMEOUT_S=240
LLM_DEADLINE_S=300
```

The three limits above suit a 24 GB GPU. On a slower machine raise `LLM_STALL_TIMEOUT_S` too. It is the longest silence allowed inside a stream, 10 seconds by default, and a local server sends a tool call in one piece, so the stream is silent for as long as the call takes to write.

A judge on the same model as the agent is good enough to try things out. In production it would approve its own mistakes, so the example file puts the judge on another provider.

### Talk to it

In a terminal:

```sh
uv run python -m supportagent.cli.chat --verbose      # the agent inside this process

../scripts/dev-server.sh up                           # or a server on 127.0.0.1:8787
uv run python -m supportagent.cli.ws_chat --verbose   # and a client on its WebSocket
../scripts/dev-server.sh down
```

Both clients print every event: tool steps, the band of each search, the verdict of the grounding check, retries, tickets.

In the browser. You need Node 20 or newer, and the backend running as above. Add the page's address to the backend's `.env` first, as `ALLOWED_ORIGINS=["http://localhost:3000"]`, and `FAULT_INJECTION=true` if you want the panel that simulates failures.

```sh
cd frontend
npm install
npm run dev          # http://localhost:3000, talks to ws://localhost:8787/ws
npm test             # the reducer and the reconnect rules
```

`NEXT_PUBLIC_WS_URL` points the page at another backend. It is read when the frontend is built.

Voice needs `DEEPGRAM_API_KEY` in the backend's `.env`. The page then shows a microphone button. A browser gives a page the microphone only on `localhost` or over HTTPS, and the page says so when it is opened any other way.

A scripted caller, for measuring without a browser. It plays WAV files as the microphone over the same socket, plays the reply into nothing at the speed of sound, and prints one line of JSON per thing it said. `--summary` turns the lines of many calls into the figures reported in [evals.md](evals.md#voice-measured):

```sh
uv run python -m supportagent.evals.speech make /tmp/clips     # synthesise the test clips, a few cents of Deepgram credit
cat > /tmp/clips/call.json <<'EOF'
[{"say": "hello.wav"}, {"say": "creds.wav"}, {"say": "story.wav", "hear_out": false}, {"say": "wait.wav", "over_ms": 2000}, {"type": "What is my refund limit?"}]
EOF
uv run python -m supportagent.cli.voice_client ws://127.0.0.1:8787/ws /tmp/clips/call.json --origin http://localhost:3000 --verbose > /tmp/clips/call.jsonl
uv run python -m supportagent.cli.voice_client --summary /tmp/clips/call.jsonl
```

### On a host

The backend needs no `.env` file. Give it the same settings as environment variables and run:

```sh
cd backend
uv sync --frozen --no-dev
uv run --no-dev python -m supportagent.cli.ingest     # migrations and the help center, safe to repeat
uv run --no-dev uvicorn --factory supportagent.api.app:create_app --host 0.0.0.0 --port "$PORT" --ws-max-size 65536 --no-proxy-headers --timeout-graceful-shutdown 15
```

Set at least `DATABASE_URL`, `OPENROUTER_API_KEY`, the model lines of `.env.example`, and for a public address:

```sh
ALLOWED_ORIGINS=["https://your-frontend.example"]
REQUIRE_ORIGIN=true        # refuse clients that send no Origin
CLIENT_ADDRESS_HEADER=x-real-ip   # the header in which the host's proxy reports the visitor
SESSION_TTL_HOURS=48        # delete conversations that have been idle for longer
DAILY_BUDGET_USD=1          # stop new turns at this much model cost in 24 hours
DAILY_SPEECH_BUDGET_USD=3   # voice ends beyond this much speech cost in 24 hours. 3 is also the default
DEEPGRAM_API_KEY=...        # voice. Without it the page shows no microphone
SECRET_KEY=...              # any long random value. It keys the hashes of PINs
```

The repo's `Dockerfile` does the same in an image that runs as a user who owns nothing but the model cache. That image is what runs on Railway, with `/health` as its health check. There, a page from the allowed origin gets a session, a client without an origin is refused, a page loaded without TLS is refused, the interactive API docs are off, and two visitors from two addresses each get their own count of new conversations, whatever headers they send.

Starting does the migrations and loads the help center. A lock makes a second container that starts at the same moment wait instead of doing the work twice.

### Visitors bring their own keys

`BYOK=true` makes a deployment that holds no model or speech key, for a public demo that should not run on your credit. Each visitor gives the page a key for one of the providers the server lists, and a Deepgram key for voice if they want it. The README's [Bring your own key](../README.md#bring-your-own-key) says what happens to a key.

```sh
BYOK=true
# The model lines of .env.example stay, without keys: on OpenRouter they are the visitor's
# defaults, and the visitor may name others. The reranker runs on the visitor's OpenRouter key.
RERANK_MODEL=openrouter:cohere/rerank-5-pro
GATE_LOW=-0.2
GATE_HIGH=0.5
GATE_GAP=1.5
# Leave out OPENROUTER_API_KEY, DEEPGRAM_API_KEY and both daily budgets. Given anyway, they are
# dropped when the settings load.
```

The other settings of a public address above still apply. Three more things:

- `EMBED_MODEL` has to be a local model. Starting embeds the help center, and the deployment has no key to do it with. The settings refuse a hosted one.
- Visitors on other providers get the local reranker of `BYOK_LOCAL_RERANK_MODEL`, with `BYOK_LOCAL_GATE_LOW`, `_HIGH` and `_GAP` as its thresholds. The `Dockerfile` puts that model into the image. `BYOK_PROVIDERS` replaces the list of providers, as JSON in the shape of `ByokProvider` in `config.py`. `BYOK_CHECKS_PER_HOUR` limits key checks per address.
- Give it a database of its own. A deployment on its own keys counts every conversation's stored cost against its daily budget, so a deployment with BYOK on that shares its database would spend that budget.

### Demo accounts

Each session gets a private copy of this data. A refund in one session does not exist in the next.

| Account | PIN | Customer | Plan | Try |
|---|---|---|---|---|
| 10482917 | 4721 | Maya Okafor, Larkspur Design Co | Pro, monthly | Refund INV-30417, which is 5 days old. INV-29880 is 35 days old and outside the window. |
| 20573846 | 9034 | Daniel Reyes, Quillon Freight | Pro, annual | Refund INV-30388. At $1,440 it is above the $500 limit and goes to billing. |
| 31764025 | 1586 | Priya Natarajan, Brindle & Wye Accounting | Pro, monthly | Charged twice for one period, INV-30212 and INV-30213 |
| 42851730 | 6672 | Oliver Brandt, Tamsin Labs | Pro, monthly, past due | No refund while a payment is past due |
| 53920164 | 2458 | Elena Sokolova, Harrowgate Robotics | Enterprise | INV-30390 is a $900 add-on and refundable. INV-30402 is $4,500 and above the limit. |
| 64037291 | 8815 | Marcus Bell, Ostrander Health Systems | Enterprise, suspended | Nothing is refunded or changed in chat |
| 75148302 | 3390 | Jun Watanabe, Pellam Studio | Free | No refunds on this plan |

Five more accounts are in `backend/src/supportagent/crm/fixtures.py`. The page offers six of the seven above under its message field: one click puts the credentials into the field.

## A five-minute tour

Nine steps on the public demo, https://fernhill-support.vercel.app, or on your own copy. Each shows one part of the system.

1. Click **Check the policy, then refund**. Four steps appear while they run: identity check, knowledge base, account, refund. The answer streams, cites its source, and a receipt shows the refund as the billing tool recorded it.
2. Click the source under the answer to read the passage the model was given. Open **Observability**: the turn's timings, tokens and cost, a timeline of every model and tool call, the retrieval scores and the verdict of the grounding check. **Prompts** has every model call as it was sent, with the PIN masked.
3. Start a new conversation and ask "How fast do you respond when we report a P1 outage?". Only a plan's passage answers that, so the agent asks you to verify and is told nothing else. Pick the Enterprise account under the message field and send it: the answer is "within 1 hour", with its source.
4. Ask "Can I connect Fernhill to Microsoft Teams?". The help center has no answer, so the turn ends in a ticket for a person. Ask "What's the weather in Boston?". That is declined without a ticket.
5. In the same conversation pick account 20573846, add "Please refund INV-30388" and send. At $1,440 the invoice is above what support may refund on Pro, so the tool refuses and opens a ticket for the billing team. The limit is a constant in the code, not a line in the prompt.
6. In **Observability**, open **Failures**. Queue **Main model down** and ask anything: the turn says it switched to the backup model. Queue **Every model down**: the turn fails with **Try again**, which picks it up where it stopped.
7. Reload the page. The conversation, its steps and the verified customer come back from the stored events.
8. Click **Voice** and start the microphone. Ask for help with a refund, talk over the reply to interrupt it, then say an account number and PIN at your own pace. Type a question after that: it is answered for the customer you verified by voice.
9. Click **Refund above the limit**, then **Desk** in the top bar. The ticket is there, with a receipt of what the assistant did and why it stopped, and the customer's account beside it. Take the ticket, approve the refund on the invoice, and send a reply. Go back to **Assistant**: the reply is in the conversation, and it is still there after a reload. Ask "Any update on my ticket?" and the assistant reads the reply with its ticket tool.

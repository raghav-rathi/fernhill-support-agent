# Integration guide

What you change to run the agent for your own product, in the order I would do it.

The demo is wired to Fernhill Workspace, an invented company with a mock billing system. Nothing in it is a plug-in point with a config file behind it. Integration means editing a small number of named files: the documents, the functions that reach your customer systems, the rules, and the name. This guide says which files, what each one promises to the rest of the code, and what the demo leaves open that a real deployment has to close.

If you want help with any of it, see [Getting help](#getting-help).

## 1. Run the demo first

Follow the [quick start](../README.md#quick-start) until `preflight` passes and the page answers on `localhost:3000`. Run the tests once. They need the database and no model, and they are what will tell you when a change breaks a rule.

```sh
cd backend
uv run pytest -q
```

## 2. Your help center

The agent answers only from the documents in [`kb/`](../kb). Each is Markdown with a short header.

```markdown
---
id: refund-policy
title: Refund policy
tiers: free, pro, enterprise
---

# Refund policy

## Pro plan refunds
<!-- tiers: pro -->

| Billing cycle | Refund window |
|---|---|
| Monthly | 14 days from the invoice date |
```

- `tiers` in the header says which plans may see the document. A `<!-- tiers: ... -->` comment under a heading narrows that section and everything below it.
- A marker fails closed. A comment that mentions tiers in the wrong place, or with a misspelled plan, stops the ingest with the file and line. It never leaves a section open to every plan.
- The chunker follows the heading tree, so write the way a help center is written: one topic per heading, tables for terms that differ by plan, numbered lists for procedures. It never splits a table, a numbered procedure or a code block.

Load them, as often as you like. A second run of the same documents writes nothing.

```sh
uv run python -m supportagent.cli.ingest
```

Plan names are `free`, `pro` and `enterprise`. They are in three places: `TIERS` in [`crm/policy.py`](../backend/src/supportagent/crm/policy.py), a `CHECK` constraint in [`sql/001_init.sql`](../backend/src/supportagent/sql/001_init.sql), and `PLAN_LABELS` in [`frontend/src/lib/labels.ts`](../frontend/src/lib/labels.ts). Other names need all three changed, and a new migration for the constraint.

Then calibrate the scope gate on your documents. The three thresholds, `GATE_LOW`, `GATE_HIGH` and `GATE_GAP`, are on the reranker's scale and were set on questions about Fernhill. Write a question set like [`evals/retrieval_dev.jsonl`](../evals/retrieval_dev.jsonl): one line per question, with the plan of whoever asks, whether your documents answer it, and the section that does.

```sh
uv run python -m supportagent.evals.retrieval ../evals/your_questions.jsonl --low -0.2 --high 0.5 --gap 1.5 --roc /tmp/roc.csv
```

It reports how the ranking and the gate did at those thresholds, by kind of question, and `--roc` writes the points to choose better ones from. Include near misses, questions your documents come close to and do not answer. They are what a relevance score gets wrong, and they are why every answer also goes to the grounding check.

## 3. Your customer systems

The tools never touch a table themselves. They call six functions in [`crm/repo.py`](../backend/src/supportagent/crm/repo.py).

| Function | Returns | Used by |
|---|---|---|
| `verify_pin` | A `Customer`, or nothing when the credentials do not match | `verify_identity` |
| `get_customer` | A `Customer` | `get_account`, and the desk's view of a case |
| `list_invoices` | The newest `Invoice` rows | `get_account`, and the desk's view of a case |
| `refund_invoice` | A `RefundOutcome` with the policy decision in it | `issue_refund`, and the desk's refund approval |
| `update_field` | A `FieldChange` | `update_account_field` |
| `create_ticket` | The ticket's ID | Every hand-off, through [`agent/tickets.py`](../backend/src/supportagent/agent/tickets.py) |

Today they run SQL against tables of fixtures. Each conversation gets a private copy of those fixtures, called a world, so one visitor's refund does not exist for the next. [`crm/world.py`](../backend/src/supportagent/crm/world.py) makes the copy from [`crm/fixtures.py`](../backend/src/supportagent/crm/fixtures.py), and every function takes a `world_id`.

To connect real systems:

1. Keep the function names and the dataclasses they return. Replace the bodies with calls to your billing system or CRM.
2. Drop the per-conversation copy. `create_world` and the `world_id` argument exist for the demo only.
3. Change the two places outside `crm/` that read these tables. [`desk/store.py`](../backend/src/supportagent/desk/store.py) shows the account, refunds and changes beside a ticket, and [`evals/suite.py`](../backend/src/supportagent/evals/suite.py) checks what a scenario left in the database.
4. Keep tickets where they are unless you have a ticket system you would rather use. The desk reads them from Postgres.

Two properties of the refund path are worth keeping when the money is real.

- **It pays at most once.** `refund_invoice` locks the customer row, then checks the policy and writes the refund in one transaction. A retried tool call, or the assistant and a person at the desk at the same moment, cannot refund an invoice twice. Against an external billing API you need the same guarantee from an idempotency key on its side. Use the customer and invoice as that key. A tool call ID changes when a model repeats a call.
- **The policy runs inside it.** The decision comes from `policy.evaluate_refund`, not from the model and not from the desk. A person approving a refund goes through the same function, so the window and the once-only rule hold for people too.

### Identity

The demo verifies a customer by an account number and a PIN given in the conversation. `verify_identity` puts the customer into the session's state, and the account tools refuse until it has. Three wrong PINs lock the conversation and open a ticket.

In a product the customer is usually signed in already. Starting a session as that customer is not built. The place for it is where a connection says hello, in [`api/app.py`](../backend/src/supportagent/api/app.py) and the `Hello` message of [`api/protocol.py`](../backend/src/supportagent/api/protocol.py). Take a token your own backend signed, check it, and put the customer where `verify_identity` puts it today, the `customer` field of the state in [`agent/state.py`](../backend/src/supportagent/agent/state.py). Then the PIN, its masking and the lockout can go.

## 4. Your rules

[`crm/policy.py`](../backend/src/supportagent/crm/policy.py) holds every number the agent may act on: refund windows by plan and billing cycle, the largest refund support may approve by plan, the window for a duplicate charge, how many PIN attempts a conversation gets, and the fields support may change. `evaluate_refund` turns them into a decision with a reason code.

Your help center states the same numbers to customers. [`tests/test_kb_policy_sync.py`](../backend/tests/test_kb_policy_sync.py) reads both and fails when they disagree. Rewrite it for your documents and keep it. It is the test that stops the agent from quoting one refund window and enforcing another.

## 5. Your tools

A tool is an `async` function with the `@tool` decorator in [`agent/tools.py`](../backend/src/supportagent/agent/tools.py), listed in `TOOLS`. Read `issue_refund` before you write one. It shows the pattern: take the customer from the session's state and never from the model's arguments, refuse when nobody is verified, call a function in `crm/`, and return a result the model can read.

What a new tool gets without asking, from the guard in [`agent/guard.py`](../backend/src/supportagent/agent/guard.py): `tool.started` and `tool.finished` events on the page, a timeout, retries for failures that may pass, and an error result the model can read for the ones that will not.

What it needs from you:

- A label for its row on the page, in `TOOL_LABELS` in [`frontend/src/lib/labels.ts`](../frontend/src/lib/labels.ts).
- A clear description. The grounding judge is given every tool's description as evidence of what the assistant can do.
- Tests against the real database, as in `tests/test_agent_tools.py`, and a scenario or two in the suite.

The loop makes one tool call per step, on purpose. A failed step then never leaves two half-finished actions behind.

## 6. The name and the wording

There is no setting for the company name yet. "Fernhill" is written into:

- The system prompt and the spoken variant, [`agent/prompts.py`](../backend/src/supportagent/agent/prompts.py)
- The judge's prompt, [`agent/judge.py`](../backend/src/supportagent/agent/judge.py)
- The fixed hand-off texts, [`agent/graph.py`](../backend/src/supportagent/agent/graph.py) and [`agent/tools.py`](../backend/src/supportagent/agent/tools.py)
- The voice's greeting, [`voice/session.py`](../backend/src/supportagent/voice/session.py), and the recogniser's key terms, `STT_KEYTERMS`
- The page: [`app/layout.tsx`](../frontend/src/app/layout.tsx), [`components/TopBar.tsx`](../frontend/src/components/TopBar.tsx), the welcome and its starter questions in [`components/Conversation.tsx`](../frontend/src/components/Conversation.tsx), and the demo accounts in [`lib/demo.ts`](../frontend/src/lib/demo.ts)

Change the prompts with care and rerun the evals after. The wording of the judge's prompt in particular was tuned against cases where it withdrew correct answers or passed wrong ones. [evals.md](evals.md) has that history.

## 7. Models and keys

Everything is in [`.env.example`](../.env.example). The agent, its fallback and the judge are three blocks, `LLM__`, `FALLBACK__` and `JUDGE__`, and each takes any OpenAI-compatible endpoint: a model name, a base URL, a key, and prices if you want the cost shown.

- Put the judge on another provider than the agent. A model checking itself approves its own mistakes. The app does not start without a judge unless you say so.
- Put the fallback on another provider too. It only helps when it has its own rate limit.
- A changed reranker needs the gate calibrated again, as in step 2.
- `uv run python -m supportagent.cli.preflight` prints the models as the app read them. `cli.gateway_check` sends one small request to each.

To pick a model on your own scenarios, `supportagent.evals.bakeoff` runs the suite for several candidates and applies a rule fixed in advance: at least 95% of scenarios, then the fastest tool chain, then the lower cost.

## 8. Voice

Voice needs a Deepgram key and nothing else. Without one the page shows no microphone and the rest works.

- `STT_KEYTERMS` are words the recogniser should expect. Put your product's name and its terms there.
- `TTS_MODEL` picks the voice.
- The limits on voice, per visitor and per day, are settings. An open microphone is paid for by the second.
- The speech models are English ones. Another language needs other models and a look at the code that reads numbers out of speech, in `voice/text.py`.

[how-it-works.md](how-it-works.md#voice) says what the voice session does and why.

## 9. Your own front end

You do not have to use the page. The backend serves two WebSockets, and the page in `frontend/` is one client of them.

- [protocol.md](protocol.md) lists every message.
- [`frontend/src/lib/protocol.ts`](../frontend/src/lib/protocol.ts) has the TypeScript types, generated from the backend's models.
- [`frontend/src/lib/state.ts`](../frontend/src/lib/state.ts) is the reducer that folds events into turns, steps and metrics. It has no React in it and can be lifted into another app.
- [`cli/ws_chat.py`](../backend/src/supportagent/cli/ws_chat.py) is a client in a terminal.

Add your page's address to `ALLOWED_ORIGINS`. The origin check protects a browser user from another site's page. It is not authentication.

## 10. The service desk

The desk works end to end and has no login. A random key in the browser's storage ties a browser's conversations to its desk, and whoever has the key can act on those tickets, refunds included. The name a person acts under is free text.

Before a real team uses it, put it behind your own sign-in and take the acting person from that. The check belongs where the desk's socket says hello, in [`api/app.py`](../backend/src/supportagent/api/app.py) and [`desk/`](../backend/src/supportagent/desk).

## 11. Evals for your domain

The suite and the judge set are about Fernhill. They will fail on your product, and they should, until you rewrite them.

- [`evals/scenarios.py`](../backend/src/supportagent/evals/scenarios.py) has 55 scripted conversations. Each says what the customer types, which tools must and must not run, what the database must hold afterwards and what the reply must say.
- [`evals/judge_cases.py`](../backend/src/supportagent/evals/judge_cases.py) has 54 replies with the right verdict for each. Half are correct and half carry one seeded error.

Write yours before you tune a prompt. Read failed runs before you trust a pass rate: most of what the first runs of this project found, they found in the stored events of a failed scenario.

## 12. Deploy

The repo's [`Dockerfile`](../Dockerfile) is the backend. It runs as a user that owns nothing but the model cache, applies the migrations and loads the help center when it starts, and answers `/health` once the database is reachable and the embedding model is loaded. CI checks that it starts within 1 GB of memory. Postgres needs the `vector` extension. The page is a static Next.js build that reads the backend's address at build time.

[running.md](running.md#on-a-host) has the commands and the settings a public address needs.

## Before real customers

The demo leaves these open. [limits.md](limits.md) has the full list.

- [ ] Sign-in for the service desk
- [ ] The customer's identity from your own session, in place of a PIN in the conversation
- [ ] Limits per visitor in Postgres or Redis, if you run more than one instance. The daily budgets and the lease on a turn already hold across instances.
- [ ] The desk's live updates on Postgres `LISTEN` or a broker, for the same reason
- [ ] An idempotency key on your billing API for refunds
- [ ] Your own scenarios and judge cases, passing
- [ ] A spending cap on the model key and on the speech key. The app's budgets are a second line, not the first.
- [ ] A session with real people on loudspeakers, if you use voice. Echo is the part nobody has tested.
- [ ] Your privacy terms for what is stored: the conversation, its events, and the prompts when `CAPTURE_PROMPTS` is on

## Getting help

I take on integration work for this project. Open an [integration request](https://github.com/raghav-rathi/fernhill-support-agent/issues/new?template=integration-help.yml) with what you run today and what you want the agent to do, or ask in [Discussions](https://github.com/raghav-rathi/fernhill-support-agent/discussions). A bug in the code goes to a [bug report](https://github.com/raghav-rathi/fernhill-support-agent/issues/new?template=bug-report.yml).

# How it works

What each part does, in the detail a person changing it needs: the turn, the tools, the guardrails, what happens when something fails, the page, the service desk and voice. [ARCHITECTURE.md](../ARCHITECTURE.md) is the shorter map, with the reasons.

## How a turn runs

```mermaid
flowchart LR
    C["Browser or terminal"] <-->|"WebSocket, numbered events"| H["Session hub"]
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
    T <--> P[("Postgres: mock CRM, pgvector, checkpoints, event log")]
```

1. `begin` stores the customer's message. If the last turn died half way, it first repairs the conversation, so the model never sees a tool call without a result.
2. `agent` calls the model with the seven tools. The model makes one tool call per step.
3. `tools` runs the call inside a guard. The guard emits `tool.started` and `tool.finished`, enforces a timeout, retries a failure that may pass, and turns any other failure into an error the model can read.
4. `check` sends the final answer and its evidence to a second model. Nothing tells the client "this is the answer" before that verdict. An answer with an unsupported statement is withdrawn. If the customer had seen or heard none of it, the reply says it could not be confirmed, and takes nothing back. An answer that stands and says the help center lacks something gets a ticket added, and the turn ends as escalated.
5. `escalate` opens a ticket and replies with fixed wording. No model writes that text. If the turn had already refunded or changed something, the reply says so.

LangGraph saves the conversation in Postgres after every step. The event log is in Postgres too, numbered per session. A turn belongs to the session and not to the socket, so it finishes and is stored even when the client has gone.

One process runs a session's turn at a time. It holds a lease in Postgres and renews it while the turn runs. A second instance, as during a deploy, cannot take the turn, and the turn of an instance that died is free again after 45 seconds.

Chat and voice are two clients of this one pipeline. The turn runner takes a mode, text or voice, and the system prompt changes with it: a spoken reply is short, has no lists or citation numbers, and names an invoice by date and amount. [ARCHITECTURE.md](../ARCHITECTURE.md) follows one turn through every part, with the storage, the failure handling and the voice pipeline.

## The seven tools

| Tool | What it does | Rules the code enforces |
|---|---|---|
| `verify_identity` | Checks an account number and PIN | Three wrong PINs lock the conversation and open a ticket. The count never resets. A call without an account number or a PIN checks nothing and is no attempt: a model makes one now and then for a customer who is verified already. |
| `get_account` | Reads plan, contract status, seats, renewal date and recent invoices | Needs a verified customer |
| `search_knowledge_base` | Searches the help center, limited to passages the customer's plan may see | Returns a band that decides what happens to the answer. See the scope gate below. |
| `issue_refund` | Refunds one invoice | 14 days for Pro monthly, 30 days otherwise, 90 days for a duplicate charge. Up to $500 on Pro and $2,000 on Enterprise. Anything above goes to the billing team as a ticket. The invoice has to be paid and not yet refunded. No refunds on Free, on a suspended account or on a past-due one. |
| `update_account_field` | Changes the billing email, contact name, contact phone or marketing opt-in | Validates the value. No other field can change. |
| `create_escalation_ticket` | Hands the case to a person | One ticket per call, even when the call is retried |
| `get_ticket_status` | Reads this conversation's tickets: where each stands, who has it, and what the support team has written to the customer | Needs a verified customer. Internal notes are never in what it returns. |

The model cannot talk its way around these. The limits are constants in `crm/policy.py`, the refund runs in one transaction that locks the customer row, and the account tools refuse until `verify_identity` has succeeded in this conversation.

## Guardrails

### Scope gate

Every search ends in one of five bands. The band comes from the reranker's best score among the passages the customer may see, and from its best score among passages written for other plans.

| Band | When | What happens |
|---|---|---|
| `answer` | The best visible passage scores at or above `GATE_HIGH` | The answer streams as it is written and is checked afterwards |
| `check` | The score is between `GATE_LOW` and `GATE_HIGH` | The answer is held back until the grounding check passes |
| `verify` | The visitor is not verified, and a passage for another plan answers much better than anything public | The agent asks for the account number and PIN. It gets nothing from the hidden passage. |
| `restricted` | The customer is verified, and a passage for another plan is a confident match | The agent says the topic belongs to another plan |
| `escalate` | Nothing scores above `GATE_LOW` | A ticket, and the hand-off text |

A search tries two wordings: the model's query, then the customer's own words without the sentences that only give an account number or a PIN. The better result stands. When the customer's latest message gave nothing but credentials, as it does right after "please verify", their own words are the question from the message before it: an account number is not a search.

`restricted` needs a confident match because the reply states a fact about the customer's plan. A weak match for another plan goes to a person.

The thresholds belong to the reranker. Change the reranker and all three settings need a new calibration with `supportagent.evals.retrieval`.

### Grounding check

A relevance score cannot tell a question the documents answer from a question they only come close to. "What was your uptime last month?" finds the page about the uptime commitment and scores high. So every final answer also goes to a judge model, together with everything the tools returned in this turn, the latest account data, who the customer is and what the tools can do.

The judge returns JSON with two findings.

1. Whether every statement is supported. An answer with any unsupported statement is withdrawn and the case goes to a person.
2. Whether the reply says that the help center lacks something the customer asked about Fernhill. The prompt asks the agent to open a ticket for such a question. When the reply stands and the turn has no ticket, the turn opens one and adds it to the reply. A question that has nothing to do with Fernhill is declined without a ticket.

If the judge is down, the answer is withheld and the turn fails as retryable. The retry reruns the check and nothing else.

The answer event, the stored copy and the prompt traces all come after the verdict. A turn stopped during the check leaves no unchecked answer behind, and the text of a rejected answer is in no trace.

The request wraps the evidence, the customer's words and the reply in tags that carry a one-time code, and it marks every line of customer and reply text with who wrote it. A customer cannot type something that reads as evidence. A tool call that did not run reaches the judge as its error code only, so text a model put into a bad call cannot pass as evidence either.

### PINs

The model has to see the PIN to pass it to `verify_identity`. Nothing else should. A redactor masks it in every event, trace, ticket and search query. It removes it from the stored conversation once the tool has used it, and again when the turn ends, in case the model repeated it. It knows a PIN however it is written: with spaces or other characters between the digits, spelled out, or partly in numerals and partly in words. It learns whatever `verify_identity` is given as one, also under a wrong argument name. While a visitor is unverified, every number of 4 to 7 digits they type is masked in what the backend stores and sends, unless it reads as an amount, a date, a count or an ID.

A spoken PIN needs more than that, because speech arrives a digit at a time and the page shows the words as they are recognised. A PIN said alone is "4", then "4 7", then "4 7 2", before it is four digits. So what is recognised goes through the redactor at every step, and three more rules apply to the customer's own words. A number of any length is masked when a word such as "PIN" stands before it, or an account number does. While the customer has been asked for the account number and the PIN, or has started to give them, every number of up to 7 digits is masked, and what follows the eighth digit of a longer one. And while nobody is verified, a spoken message that is nothing but a number is masked from its first digit. An audit of the first version found the first three digits of a PIN on the page for a moment in most cases. `evals.speech pins` now checks every transcript the recogniser sends on the way, 1,572 of them over 20 clips heard four ways. A digit of the PIN could be read in one: the recogniser wrote "The dentist three" for "The PIN is three", for a quarter of a second. That case is fixed and is a test.

A conversation that another process picks up later still masks its PINs. The session stores keyed hashes of them, never the PINs, and the new process tries every stretch of digits or number words that its mask would cover against those hashes.

Two gaps remain. A PIN typed in a message stays in the saved conversation until the model calls the tool. If it never does, the PIN is masked when the next turn ends. And a customer who says a PIN in two halves, in two messages, with no word that names it and without having been asked, has the halves masked on the page and in the stored events, and in the saved conversation only once the model has used the whole PIN.

## When things fail

- A model call has four time limits: until the first token, between two chunks of the stream, for one attempt, and for the whole call with its retries. Rate limits and server errors are retried with backoff, and a `retry-after` header is obeyed. A billing error is not retried, because waiting does not clear it.
- Each model has its own retry budget. When the first model is exhausted, a fallback model on another provider takes over, if one is configured.
- An error that arrives in the middle of a stream is handled like one at the start. The half-written text is dropped and the client gets an `llm.reset` event.
- A tool that keeps failing produces an error the model reads. The model then says so or opens a ticket.
- A client that reconnects sends the last event number it saw. It gets the stored events it missed, a marker where the replay ends, then the live stream, each event exactly once.
- Every message carries an ID that its turn hands back. After a reconnect the page knows whether its last message arrived. If not, the text goes back into the field. It is never sent twice behind the visitor's back.
- `turn.cancel` stops a running turn. `turn.retry` resumes a failed or stopped turn from its last saved step, at most 3 times per turn.
- The server closes a connection with a code that says what to do next: come back at once after falling behind, come back when the visitor returns after idling, wait after too many conversations, start a new conversation when the old one has expired. The page follows the code.
- With `FAULT_INJECTION=true` a client can queue simulated timeouts, rate limits, outages and tool failures for its own session. That is how the failure paths get shown in a demo, and it is on at the public address.
- When the speech service fails, voice turns off with a message and the conversation goes on in text. The Voice section says what is retried first.
- One address can start 30 conversations an hour and hold 12 connections. A conversation takes 60 messages and 4 connections. `DAILY_BUDGET_USD` stops new turns once the stored model cost of the last 24 hours reaches it. A model call that was cut short reports no usage, so it is stored as a call of unknown cost and counted at a fixed amount: stopping turns is no way around the budget. A conversation is kept for at least a day after its last use, whatever `SESSION_TTL_HOURS` says: the budgets are read from the stored events, and a conversation purged sooner would take its spend along.
- Voice has limits of its own, because an open microphone is paid for by the second whether anyone speaks or not. One address can hold 2 of the 4 voice lines, turn voice on 6 times a minute, and use an hour of it in 24 hours. `DAILY_SPEECH_BUDGET_USD` is the stored cost of speech in 24 hours, 3 dollars unless set otherwise: at that limit voice does not come on, a voice session that is on ends within half a minute, and typed messages go on. All are settings, and the page says so when the server turns it away.
- `/health` answers once the database is reachable and the embedding model is loaded, so a host that waits for it sends no visitor to a process that is still starting.

## The chat UI

The page is a fold over the event stream. `lib/state.ts` is one reducer that turns events into turns, steps and metrics, and every part of the page reads its result. Stored events replay through the same reducer, so a reload shows the conversation as it happened.

- Step indicators. Each tool call is a row: a spinner and "Searching the knowledge base…" while it runs, then its result and duration. Retries, a switch to the backup model and the grounding check are rows too. A step the turn ended in stops spinning.
- The answer streams as it is written and is marked as confirmed only after its check. Text the model wrote before a tool call is dropped, and a withdrawn answer is replaced by the hand-off with a note that says so. Lists and tables in an answer are shown as lists and tables.
- Evidence. A citation or a source chip opens the passage the assistant was given, laid out as the help center has it. A refund shows a receipt taken from the tool's own record, not from the model's words. A hand-off shows the ticket with the case summary and a button to copy it.
- A reply in progress can be stopped and resumed. A failed turn offers Try again, which picks up after the last finished step.
- The connection reconnects by rules that depend on why it closed, and asks for the events it missed. A message that did not arrive comes back into the field.
- The observability drawer reads the same state: no second data path, so what it shows cannot disagree with the chat. Prompt traces are fetched when their tab is opened, which keeps a reload small.
- The drawer takes the focus when it opens and gives it back, closes on Escape, is a dialog over an inert page on a narrow screen, and its tabs work with the arrow keys.

The page sends a content security policy that names the backend as the only place it may connect to, and refuses to be framed.

The look follows a design file the project owner supplied: a light, flat system in the manner of a developer tool. One near-white canvas, near-black type, hairline rings where another system would use shadows, 6px corners, Geist for text and Geist Mono for labels, IDs and figures. Green is the one colour, and it marks only what went through. State is shown by a glyph and words. A reply written by a person is the one inverted card on the page.

Checked in a browser against the live backend, on the lab build and on the public address: the full chain of identity check, policy search, account read and refund with its receipt, opening a source, the drawer's metrics and its prompts on request, a hand-off with its ticket, a ticket added to an answer that left a question open, a failed grounding check and its retry, stop and resume, a reload, and a phone-sized screen. The reducers, the reconnect rules, the voice link, the Stop rules and the audio worklets have 133 tests. The case of a message lost on its way is covered by those tests and was not reproduced in a live browser.

## The service desk

A hand-off is where most assistants end. Here it is where a second screen begins. **Desk** in the top bar is the inbox a support team would work from, and it is wired to the conversations end to end.

- Tickets arrive live. The moment a tool or a guardrail opens a ticket, every open desk of the workspace lists it. The desk has its own WebSocket, `/desk`, with a typed protocol of its own.
- The hand-off receipt. Each ticket opens with what the customer asked, each tool the assistant ran and how it ended, what it searched and how well that matched, the verdict of the grounding check, what the customer was told, and one sentence on why the assistant stopped. The server reads all of it from the stored events of the turn. No model writes it, so it says what happened and not what a model says happened. For a spoken turn that was cut off it also says how much of the reply the customer heard.
- The customer's account sits beside the ticket: plan, status, invoices, refunds and what changed in the conversation.
- A person can take the ticket, set its status and priority, write an internal note, or reply. The reply and the note look different on purpose, because sending the wrong one is the mistake to prevent.
- A reply reaches the customer where they asked. It is stored as an event of their conversation, so it shows at once, survives a reload, and is in the transcript. A note never leaves the desk. Changes of hands and of status reach the customer as one line each. A change of priority does not.
- The billing team can approve what the assistant may not. A refund above the support limit, or on a suspended account, is refused by the tool and sent to the desk. There a person approves it with one click. It runs through the same transaction as the assistant's refunds, so the refund window, the once-only rule and the past-due rule still hold for people.
- The assistant knows what the desk did. Asked about a ticket, it calls `get_ticket_status` and answers from the result, which the grounding check sees as evidence like any other tool result.
- Five figures at the top: open, waiting on the customer, resolved, the share of turns the assistant settled without a person, and the median time to a first reply.

Who sees which tickets. There is no login in this demo. A browser makes up a random key once and keeps it. Each conversation it starts joins that workspace, the server stores a hash of the key with the session, and a desk lists the tickets of its own workspace and can act on no other. A conversation stays in the workspace it joined first. The desk names a ticket by an opaque key of its own, never by the conversation's ID, which is the conversation's only credential.

Checked in a browser: a refund above the limit turned into a ticket on the desk while the turn was still running, the ticket was taken, a note written, the refund approved and a reply sent with "resolved", the reply and the refund appeared in the conversation and again after a reload, and "Any update on my ticket?" was answered from the ticket tool with the reply's own words. Nine tests drive the same paths over the real sockets, among them that another workspace can neither see nor touch a ticket and that a note is in nothing the conversation stores.

## Voice

Voice is one more client of the turn runner. The backend hears the customer through Deepgram Flux, starts a turn for each thing they say, and speaks the answer through Deepgram Flux TTS. Audio travels as binary frames on the socket that carries the events: the microphone at 16 kHz in 80 ms pieces one way, the reply at 24 kHz the other way. A spoken turn is stored like a typed one, with its mode, so a typed question after a spoken identity check is answered for the verified customer.

```mermaid
flowchart LR
    M["Microphone worklet"] -->|"binary frames"| V["Voice session"]
    V -->|"audio"| F["Flux: speech to text, turn events"]
    F -->|"start of turn, words so far, end of turn"| V
    V -->|"message"| H["Session hub and the agent loop"]
    H -->|"events"| V
    V -->|"answer text"| T["Flux TTS, one connection per reply"]
    T -->|"audio"| V
    V -->|"binary frames, pause and flush"| P["Playback worklet"]
    P -->|"playhead"| V
```

Four rules decide what the voice session does.

1. Nothing unconfirmed is spoken. Text a model writes on the way to a tool call is never said. An answer that rests on what a tool returned, a policy, an amount, an account, is said only after its grounding check has passed. Typed, such an answer streams to the screen while it is checked and is taken off if it fails. Words that were said cannot be taken off, so voice waits. While the turn's first tool runs the customer hears one sentence of the app's own, such as "Let me check that for you." It says what is being done and claims nothing. A reply that used no tool, a greeting or a question back, is said once the model has finished writing it, while its check runs. If it fails the check it is cut off and the correction is said in its place. If the turn fails before a verdict, the customer is told to disregard what they heard.
2. The customer can always interrupt: by speaking, with the Stop button, the space bar or Escape. Playback pauses when the microphone gets much louder than it has been while the reply played, which is about a sixth of a second after they start. Flux reports a turn once it has a word, half a second later. If no turn follows, playback goes on. If the words Flux hears are the reply's own, coming back through the microphone, playback goes on too. Otherwise the reply is cancelled. The backend tells the voice where playback stood and gets back the words that had been played. Those are stored with the session, and the next turn, spoken or typed, puts them into the conversation in place of the full reply. The model then reads only what the customer heard, followed by a note that they interrupted.
3. An interruption gets no answer past its check. This is about a reply that used no tool, which is said while it is checked. If the customer speaks over it in that second, the voice stops and the check runs on. What they said waits for the verdict. If the check fails, they hear the correction before anything else, and the model reads the correction and not the words they heard. A correction they speak over stays in the conversation whole, with a note of how much of it they heard. If the check never finishes, the words they heard go into the conversation marked as unverified, not as something the assistant said. They go in with the next spoken turn. If the customer types instead, or picks the failed turn up again and it ends with an answer, they are left out: the conversation has gone on without them, and put in late they would replace an answer that stood.
4. Numbers get time. When a reply asks for the account number or the PIN, or the customer starts to read digits out, the recogniser is switched to write digits as numerals and to wait out pauses for as long as the turn has a digit in it. The turn ends when twelve digits are in and nothing in what was heard has changed for 0.6 s, or after 3 s of silence. A digit the recogniser puts right, or a word after the number, starts that wait again. A change in how it spaces or points the number does not: it goes on making those for a second after the last digit. A sentence without a digit ends the way any other does. A digit that only sizes a number, "my 8 digit account number", is not counted as one of its digits.

What is done to make it answer sooner.

- The model starts before the turn does. Flux says early that a turn may be over, and says so for certain a quarter of a second later at the median, 0.6 s later for the turns that take longest to end. The agent's first model call goes out on the early signal, with exactly the prompt the turn would send. If the turn then ends on the same words, it takes that call in place of making its own. If the customer went on speaking, the call is dropped: it is left to finish, and what it cost is stored where the daily budget counts it. On 34 test clips 14 calls were for nothing, at about $0.0004 each.
- A model call of a spoken turn that has sent no token after 0.45 s is sent a second time, and the answer is whichever of the two starts first. The first token took 0.25 s at the median on the hosted model, more than 0.8 s for one call in fourteen, and five seconds now and then. The cost counts the prompt twice for such a call.
- A turn's speech starts with its first sound. Flux TTS begins a reply with silence, sometimes more than a second of it. Whatever silence comes before the first sound is left out, except the last 40 ms.
- While a tool runs, the customer is not left in silence: "one moment" is on its way a tenth of a second after the tool starts, and the checked answer follows it.

Two things about the voice were measured and are worked around.

- On a connection that has already spoken, Flux TTS begins the next reply with silence: about a second in most of 18 trials, 4.3 s in the worst. The first reply on a connection starts within a fifth of a second. So every reply gets a connection of its own. It is opened when the customer begins to speak or a turn starts. Opened sooner, it sat idle through a quiet minute, was closed by the service and opened again, over and over. A service that closes a connection as soon as it is open is not asked for another for half a minute.
- In most sessions the voice pauses for a second or more between sentences, in one trial for 4.6 s. Silence beyond 240 ms is left out of what the client gets, except the last 40 ms before the voice goes on. The reply keeps the places where audio was left out, so an interruption is still reported in the voice's own time.

The page shows a microphone button when the server has voice. The first time it is pressed in a page, the panel says what voice does with the visitor's speech and offers Start microphone. Only that button opens the microphone. With voice on there is a level meter for each side, the customer's words as they are recognised, what the assistant is doing, a Stop button and an End voice button. Stop is there for as long as voice is on, and stops whatever is running: the reply being spoken, the spoken turn being thought about, or a typed message's turn. The space bar and Escape press it, unless the keyboard's focus is on a control the visitor reached with the keyboard, in a text field, or inside the observability drawer. With nothing to stop, both keys do what they do on any page. A spoken message is marked as spoken. A reply that was cut off is dimmed, with the words that were heard above it. The panel says that the visitor is talking to an AI, that speech goes to Deepgram, and that the demo keeps the words and no audio. The drawer gains a voice section per turn: the wait for the end of the turn, the model's first token, the voice's first sound, the time from the last word to the first sound as the server and as the browser measured it, and the cost of speech.

Deepgram is asked not to keep what voice sends it. Both speech sockets are opened with its `mip_opt_out=true`. By Deepgram's documentation that keeps a request out of its model improvement program, and the audio and text of such a request are held only for as long as it takes to process them. The panel says so before the microphone opens. That is Deepgram's statement about its own service, and nothing this project can measure.

A typed message works while voice is on. Its turn is answered in text, and it is not stopped by someone speaking: what was said waits for it to end and then starts a turn of its own.

The browser is asked to cancel the echo of everything it plays, and the page reads back what it got. Only that, or a plain yes from a browser that does not name the kinds, counts. Without it the microphone hears the reply, so speech during a reply is not taken as an interruption, and the panel says to use Stop or the keys. What is said right after Stop counts again. Whether the recogniser is hearing the reply or the customer is decided on runs of words the player has reached, with a number counting as a number however it is spelled. Words the reply was only going to say cannot be its echo, and a sentence that opens with "wait" or "stop" never is. Where the microphone has heard the reply once in a conversation, playback is no longer paused for it: it goes on until words come that the reply does not have.

When the speech service fails, voice turns off and the conversation goes on in text. A recogniser connection that drops is opened again once. A voice connection that drops takes its reply with it, and so does one that takes the text and sends no audio for five seconds. The text of that reply is on the screen. A connection that the service closes once a reply's audio is complete cuts nothing. A second failure within half a minute ends voice with a message. A microphone that is unplugged ends voice with a message too. A voice session lasts at most ten minutes and ends after two minutes in which nobody speaks. What one visitor may use of it is under When things fail.

A review of this code after both audits found more in the same paths. Fixed since: a number in digit mode was ended 0.6 s after its twelfth digit, also while the recogniser was still correcting one. A Stop that crossed a flush from the server on the way stopped the reply after it as well. A voice started right after another had ended could take that one's last flush for its own and then pass over its own first ones. Words heard of an answer whose turn failed could be written over a typed turn's answer, or over the same answer once a retry had confirmed it. A note about a reply that was over could cancel a typed turn that had just begun. Two windows that took the voice over at the same moment could both keep it. A voice whose inbox ran over never finished shutting down, and its line stayed taken. These fixes are deployed. The figures under Voice, measured are from before them: the voice gate was not run again, and a spoken conversation in a browser was.

## Where things are in the code

```text
backend/src/supportagent/
  agent/      the graph, the seven tools, the tool guard, the judge, prompts, tickets, a model call
              started ahead of its turn
  desk/       the service desk: its messages, its queries and actions, the hand-off receipt,
              and the bus that tells open desks of a change
  api/        FastAPI app, session hub, client messages, limits per visitor and the daily budgets
  voice/      the voice session, Deepgram's two sockets, text on its way into and out of speech
  crm/        mock customers, policy constants, queries, per-session worlds
  kb/         chunker, ingest, hybrid retrieval, local and hosted embedders and rerankers
  llm/        one client for every model call: retries, budget, deadline, fallback, faults, cost
  evals/      retrieval, judge, scenario suite, bake-off, speech
  cli/        preflight, ingest, chat, ws_chat, voice_client, gen_types, gateway_check
  sql/        forward-only migrations
  redact.py   keeps PINs out of what is stored and sent
  session.py  runs one turn and reports it as events
  eventlog.py numbers a session's events, stores them, and holds the lease on a turn
backend/tests/   the tests
kb/              16 help center documents, 96 chunks after ingest
evals/           question sets and bake-off candidate files
frontend/src/
  app/           layout, the one page, design tokens in globals.css
  components/    conversation, one turn, composer, voice panel, top bar, observability drawer,
                 the desk's inbox and one case, a reply from the desk in the conversation
  lib/state.ts   the reducer that folds the event stream into what the page shows
  lib/session.ts the WebSocket client: resume, reconnect, retry, cancel
  lib/desk.ts    the desk's socket and the reducer for what it sends
  lib/workspace.ts the key that ties a browser's conversations to its desk
  lib/voice.ts   microphone audio out, reply audio in, the playhead reported to the server
  lib/stop.ts    what Stop stops, and which key presses count as pressing it
  lib/audio.ts   the audio engine around the two worklets
  lib/reconnect.ts what to do after a close, by its code
  lib/protocol.ts generated from the backend's models
frontend/public/worklets/  capture at 16 kHz, playback with an exact playhead, pause and flush
scripts/         dev database and dev server
docs/            this file, running it, the integration guide, the protocol, the evals, known limits
ARCHITECTURE.md  how it is built and why, with diagrams
Dockerfile       the backend image
.github/workflows/ci.yml  backend tests, frontend checks and build, a start of the image
.github/ISSUE_TEMPLATE/   a bug report and an integration request
```

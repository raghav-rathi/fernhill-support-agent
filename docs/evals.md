# Evals and what was measured

The eval sets, how to run them, every figure they gave, and under each table what the figure does not show. The last section says how the project was built and reviewed.

## Evals

```sh
uv run python -m supportagent.evals.retrieval ../evals/retrieval_dev.jsonl ../evals/retrieval_heldout.jsonl
uv run python -m supportagent.evals.judge --runs 3
uv run python -m supportagent.evals.suite
uv run python -m supportagent.evals.bakeoff ../evals/candidates.hosted.json
```

- `retrieval` measures ranking and the scope gate on labeled questions. One set of 68 questions was written alongside the documents. Outside reviewers wrote a second set of 42.
- `judge` runs the grounding judge on 54 replies whose right verdict is known. Half are correct, half carry one seeded error. For the correct ones it also checks the judge's second finding: whether the reply leaves a Fernhill question open.
- `suite` runs 55 scripted conversations against the configured model and checks which tools ran, what the database holds afterwards and what the agent said.
- `bakeoff` runs the suite for several candidate models and picks one by a rule fixed in advance: at least 95% of scenarios, then the fastest tool chain, then the lower cost. Every candidate runs without a fallback, is graded by another model, and gets the app's default time limits whatever the environment says. The speed that is compared leaves out the grounding check, because another model runs it.
- `speech` measures Deepgram itself: `wer` reads 20 sentences of this domain to the recogniser with and without the key terms, `digits` reads 20 account numbers and PINs with pauses with the recogniser's digit settings and with its usual ones, `pins` puts everything the recogniser writes on the way through those clips through the redactor, in the state the app would have it in, `heard` transcribes a recording. `make` synthesises the clips. It needs `DEEPGRAM_API_KEY`.
- `cli.voice_client` is the scripted caller described in [running.md](running.md#talk-to-it). The voice figures below are what its `--summary` prints for the calls of a run.

### Results

Hosted models through OpenRouter. The bake-off is from 2026-11-26. Every other row is from 2026-11-28. The tests, the suite and the judge ran on the code with the service desk, which changed the prompt and added a tool. The retrieval rows, the three conversations at once and the spoken part of the browser run are from earlier that day, on the code before it, and nothing since touches what they measure.

| Check | Result |
|---|---|
| Tests | 616 backend and 133 frontend pass, locally and in CI |
| Bake-off, 55 conversations run 3 times | Gemma 4 31B passed 164 of 165 with a median tool chain of 2.0 s at $0.0005 a turn, and is the agent model. Gemini 3.6 Flash passed 156 and GPT-6 Luna 155. |
| Scenario suite, 55 conversations once | 55 passed, interval 93.5% to 100%. From the customer's message: first sign of work after 0.3 s, approved answer after 2.4 s at the median and 7.4 s at the 95th percentile. |
| Grounding judge, Gemini 3.6 Flash, 54 replies once | 0 misses on 27 seeded errors. 0 false alarms on 27 correct replies. Of the replies that leave a question open, 4 of 4 were flagged, and none of the 23 that settle it. Run twice on the code before the desk: 0 misses and 1 false alarm in 54 each. |
| Retrieval, Cohere rerank-5-pro | The right section is first for 69 of 74 answerable questions and in the top 5 for all 74. A search takes 0.27 s at the median, nearly all of it the hosted reranker. |
| Scope gate, 110 questions | 1 of 74 answerable questions escalated. 0 of 9 off-topic questions accepted. 2 of 22 near misses pass the threshold and are held for the grounding check. 5 of 5 questions that belong to another plan sent to verify or told the plan. |
| Three conversations at once on the deployed backend, six turns each | 18 of 18 turns finished, 2.1 s at the median, 6.0 s the slowest. Every stream arrived in order, and a second connection read each conversation back whole. |
| The public address in a browser | The tour in [running.md](running.md#a-five-minute-tour), step by step, and the page at 390 px. Spoken, in Chrome with a recording as its microphone: the greeting, a spoken turn, a reply cut off by speech with what was heard of it, an account number and PIN with the PIN masked, a turn with a tool, and a typed question answered for the customer verified by voice. No error in the page's console. The service desk, typed: step 9 of the tour. |

Read these with care.

- Qwen3.8-27B on Cerebras passed 15 of 15 screening conversations with the fastest tool chain, 1.6 s, in an earlier run. In the full bake-off Cerebras answered with rate limits at three conversations at once, so it was not compared. It may be the better model at a higher rate limit.
- Claude Haiku 4.5 and GLM-5.2 passed 13 and 12 of 15 in screening and did not reach the full run.
- The scenarios, the judge cases and the prompts have one author. The gate thresholds were tuned on the same 110 questions they are reported on, and two suite checks were loosened after a first bake-off run showed them failing correct answers.
- The suite ran once on the final code. In the run before it, its one failure was "What was your uptime last month?", answered by sending the customer to the status page, which is where the help center says the incident history is. The scenario wanted a ticket. It now accepts that reply, a change made after seeing it fail.
- The judge is not perfectly steady. During this pass it called one correct reply unsupported in about one run in three, because the test case never said which plan the customer was on. The app always says, and the eval now does too. In the last run it called "Two weeks from the date on the invoice" unsupported once in two, where the passage says 14 days.
- Nine off-topic questions are few.

### Voice, measured

On the deployed backend, with `supportagent.cli.voice_client` running on a lab machine. It plays WAV files as the microphone in real time, sends each 80 ms piece when a microphone would have it, and plays the reply into a playhead that moves at the speed of sound. Its clock for the first sound stops at the first sample that is not silence. The clips are synthetic speech from Deepgram's Aura voices: two voices in the dialogue clips, six in the digit and word-error sets.

Three runs on 2026-11-27: before the audits at 01:34 (13 calls, on a clock 0.1 to 0.2 s kinder than the one described above), after the first audit at 05:13 (commit `796f751`, 30 calls before the app's own limit on new conversations per address stopped it), and after both at 06:33 (commit `bf32dd3`, 39 calls). The table has the first and the last.

| Check | Target | Before the audits | After both |
|---|---|---|---|
| First sound of the reply after the end of the customer's speech, turns without tools in the 8 gate calls | 1.0 s at the median, 2.0 s at the 95th percentile | Missed. 1.07 s and 2.26 s over 18 turns. | Met, with little room. 0.95 s and 1.95 s over 40 turns, from 0.39 s to 2.93 s. The run before it: 0.85 s and 1.72 s over 39 turns. Over every turn without a tool in the last run, 78 of them: 0.95 s and 2.11 s. |
| Where that time goes | | Flux called the turn over 0.53 s after the last sound, and the model and the voice took 0.48 s. | The turn starts 0.49 s after the last sound at the median. The first sound follows 0.31 s later at the median, 1.36 s at the 95th percentile. The model's first call began 0.29 s before the turn at the median, in 40 of 40 turns, and took 0.31 s at the median and 1.41 s at the 95th percentile. Its slow starts are what is left of the tail. |
| Turns with tools | none set | The answer after 2.2 s at the median, said while it was checked, 6 turns. | "One moment" after 1.37 s at the median. The checked answer after 3.99 s at the median, from 2.48 s to 7.06 s, 29 turns: 3.9 s with one tool, 4.8 s with two. |
| Playback paused after the customer starts to speak over a reply, 10 interruptions | 0.4 s at the median | Missed. 0.76 s, from 0.29 s to 0.95 s. | Met. 0.19 s in 10 of 10, from 0.184 s to 0.189 s. The reply is cut for good 0.60 s after they start. |
| What is stored of a reply that was cut off | The same words that were played | Never more. The same words in 5 of 11, one word short in 5, two in 1. | Never more. The same words in 3 of 12, a word or part of one short in 8, two words short in 1. The audio the caller had played was transcribed and compared. |
| Account number and PIN said with pauses of 0.7 to 2.0 s, 20 clips | None cut into pieces | 0 of 20, measured on the recogniser alone. | 0 of 20, through the app. The account number reached the tool right in 19 of 20, and the six clips of demo accounts verified. |
| Word error rate on 20 sentences of this domain, 173 words | reported | 0.0% with the key terms, 0.6% without | not rerun |
| A spoken PIN in what the recogniser writes, every transcript on the way, 20 clips heard four ways | No digit of it readable | Reported as 0 of 132, which counted finished transcripts. On the way, 230 of 1,572 showed a digit of the PIN. | 0 of 1,572, the recogniser's own transcripts replayed through the redactor as it is. |
| One memory across modes | A typed question after a spoken identity check is answered for that customer | Yes | Yes |
| Browser | | Chrome with a recording as its microphone, on the public address | The same after the last deploy: the notice before the microphone, a spoken turn, Stop. On the dev backend also the space bar with the focus left on a button by the mouse, and the page and the drawer at 390 px. |

Read these with care too.

- The speech is synthetic and comes from the vendor whose recogniser hears it. A person on a laptop microphone in a room is harder. Nobody has yet talked to it on loudspeakers, which is where echo decides whether interrupting by speech works.
- The 0 of 1,572 for a spoken PIN is weaker than it reads. To tell the PIN's digits from the account number's, the check replaces every digit of the clip with a marker before the redactor sees the transcript. The redactor does not treat all number words alike: a lone "oh" or "one" is left alone where a lone "nine" is masked. So a pass on the marked text does not prove that each transcript as the recogniser wrote it was masked. The check also takes the turns from how the transcript changes and not from recorded turn IDs.
- The first-sound target is met by little. In the last run 18 of 40 turns took more than a second and 2 more than two, and over all 78 turns without a tool the 95th percentile was 2.11 s. What varies is the model's time to its first token, from hour to hour: 1.10 s at the 95th percentile in one run and 1.41 s in the next.
- A spoken turn that uses a tool answers later than it did, by the time its check takes. That is the price of not saying what has not been checked. The check took 2.5 s once in these runs, where it usually takes one. Since this run the judge of a spoken turn is asked a second time when it has sent nothing after 1.2 s, and "one moment" is shorter: neither is in the figures above.
- "End of the customer's speech" is the last sample above -36 dB in the clip. The server's own figure counts from the end of the last word as Flux timed it, which is earlier.
- The stored text of a cut-off reply is what the voice reports as spoken at the place the player stopped. It runs about a word behind the audio. Asking it for a later place would risk the other error, which is the one that matters: the model taking for heard what was not.
- The same correct answer to "What can you help me with?" was taken back by the grounding judge in 3 of 7 live runs before the phase's first deploy. After the evidence was given two sentences on what the assistant is for, it has stood since.
- The three runs came to $2.24 at list prices, most of it speech on Deepgram's free credit. Model calls for both audits, the runs included, came to $0.52.

## How it was built and reviewed

1. Phase 1, the agent core: done. Open from it: a rerun of Qwen3.8-27B at a rate limit that allows it.
2. Phase 2, the chat UI and the first deploy: done. Two outside reviews after it led to a hardening pass, which is the commit history from `6e9a2b3` on.
3. Phase 3, voice: done, and audited three times. Open from it: the project owner's own session on loudspeakers and on headphones.
4. Phase 4, hardening and the write-up: done. Fixed from an end-to-end review: a search that ran on the customer's credentials, two figures in the drawer that timed different sounds, a ticket with another customer's lines, and a message field that could stay disabled. Fixed from a run of the public address in a browser: a PIN attempt that the backup model wasted for a verified customer, a table shown as text and its last row lost to a sentence added after it, a source card that kept loading, and a wrong line for an identity check after a change of account. Left out by choice: an access code in front of the demo, an uptime check from outside, and another run of the voice gate.
5. After the phases: the service desk, a seventh tool, and a new look for the whole page. Not rerun for it: the voice gate, and the retrieval eval, which nothing here touches.

The page is built and deployed by Vercel from this repo on every push to `main`. The backend is deployed to Railway by hand. CI runs on every push.

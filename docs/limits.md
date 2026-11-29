# Known limits

What this project does not do, or does only for a demo. Read it before you put the agent in front of customers. [ARCHITECTURE.md](../ARCHITECTURE.md#what-i-would-change-for-a-real-product) says what I would change first.

- The limits per address are counted in one process's memory. Several backend processes would each count for themselves, and a restart forgets the counts. The daily budget and the lease on a turn are in Postgres and hold across processes.
- The service desk has no login. A workspace key in the browser's storage is what a login would be: whoever has it sees that workspace's tickets and can act on them, refunds included. The name a person acts under is free text.
- Open desks hear of a change through a bus in one process's memory, like the limits above. With several backend processes a desk would see another process's change when it next loads.
- A reply from the desk is shown in the conversation and is not spoken. A customer in a voice call sees it on the screen.
- A ticket can be reopened and refunded only by hand. Nothing times a ticket out, and nothing reminds anyone of one.
- A browser is checked by an origin allowlist. A client that is not a browser can send any origin, so the limits above and a spending cap on the model key are what bound the cost.
- The ticket for an unanswered question depends on two models. The agent is asked to open it, and the judge flags a reply that says the help center lacks something. A reply that does neither gets no ticket.
- A PIN that was typed and never used stays in the saved conversation for one more turn.
- The wrong-PIN lockout counts per conversation. A new conversation starts a new count.
- The agent model is pinned to two providers. One of them does not state its quantization on OpenRouter.
- The local reranker does not hold the scope gate. Use the hosted one, as the example settings do.
- The page's content security policy allows inline scripts, which Next.js needs for a statically built page.
- The CRM is a set of fixtures. Nothing here talks to a real billing system.
- Voice has been heard by a recogniser and by a scripted caller, not by a person. Echo on loudspeakers is the untested part. Two things depend on it: the guard against the assistant hearing itself, which compares words, and the pause on the microphone getting loud, which assumes the reply leaves little in the microphone. Both step back when they see the reply in the microphone, and both have only run in tests and on audio without an echo. Which words the reply has reached is worked out from the player's reports, a few a second, with a second's allowance.
- How long a caller waits for the first sound depends mostly on two things this app does not control: how long the recogniser takes to call a turn over, which is longer after a statement than after a question, and how long the model takes to its first token, which varies from call to call.
- After an interruption the conversation holds a word less than the customer heard more often than not, and never more. A browser's player counts audio as played when it hands it to the sound card, which is right for what is cut: what was handed over is heard.
- A model call that is dropped or cut short has been paid for in part, and its provider reports no usage for it. It is counted at a fixed amount, which can be more or less than it cost.
- The voice's greeting is no turn of the conversation: what it cost is stored, and its words are not in the transcript. The same goes for "one moment".
- In a spoken turn an answer that uses a tool comes later than it would on a screen, by the time its check takes. "One moment" covers the wait. A reply that uses no tool is still said before its check, so a wrong one is heard before it is taken back.
- After a lockout or a change of account, a passage is handed out only if the plan of whoever is verified now may read it, the page asks again for the passages it had, and a ticket on the new account carries no line from before that account came in. The prompt traces of earlier turns are not hidden: the conversation on the page shows the same account data, and New conversation is what clears both.
- A spoken answer carries no citation numbers, so the page has no source chips for it. The drawer still shows what the search returned.
- Leaving silence out of the voice's audio shortens its pauses. It cannot bring the next words in sooner, so a long pause of the voice can still be heard as a short gap.
- With `BYOK=true` a visitor's key passes through the server and lives in its memory while the conversation is open. Nothing stores or logs it, but the visitor has to trust the deployment with it. A key with a spending limit, deleted afterwards, is what the page asks for.
- With `BYOK=true` only OpenRouter runs the measured setup. On the other providers the agent has no fallback model, help center search uses the local reranker named above, which does not hold the scope gate, and no eval has run on their models. The drawer shows no cost for them, since the server knows no prices.
- With `BYOK=true` the check of a key sends one short request to each of its models. A model that passes it can still fail later, and a turn that fails on a refused key says so.

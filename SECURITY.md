# Security

## Reporting a vulnerability

Please do not open a public issue for a vulnerability. Use **Report a vulnerability** under the repository's Security tab, which opens a private advisory that only the maintainer sees. Say what you found, how to reproduce it, and what it lets someone do.

You will get an answer there. A fix goes out with credit to you unless you ask otherwise.

## What counts

Anything that lets someone do what the design says they cannot. Some examples:

- Reading a PIN from an event, a prompt trace, a ticket, a search query or a stored conversation
- Reading or changing another conversation, or a ticket of another workspace
- An account tool running for a customer who was not verified in that conversation
- A refund above the limit, outside its window, or paid twice
- Text a customer typed reaching the grounding judge as evidence
- A passage for one plan shown to a customer on another
- A way around the limits per visitor or the daily budgets

## Known and by design

These are limits of a demo, listed in [docs/limits.md](docs/limits.md), and not reports to file.

- The service desk has no login. A key in the browser's storage scopes it.
- The origin check is not authentication. A client that is not a browser can send any origin.
- The public demo has fault injection on, so that visitors can see how the agent recovers.
- The demo accounts and their PINs are public.

## The public demo

The demo at fernhill-support.vercel.app runs on invented data. Please do not run load tests against it. It has a small daily budget, and using it up turns the demo off for everyone else.

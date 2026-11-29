# Contributing

Bug reports, fixes and improvements are welcome. For anything larger than a fix, open an issue first and say what you have in mind, so nobody builds something that does not fit.

## Set up

Follow the [quick start](README.md#quick-start). You need uv, Docker and Node 20 or newer. The tests need the database and no model key.

## Before a pull request

Run what CI runs.

```sh
cd backend
uv run ruff check . && uv run ruff format --check .
uv run pytest -q
uv run python -m supportagent.cli.gen_types --check   # the TypeScript types match the backend's models

cd ../frontend
npm run typecheck && npm run lint && npm test && npm run build
```

If you changed a message of either socket, run `uv run python -m supportagent.cli.gen_types` and commit `frontend/src/lib/protocol.ts` with it.

## What a change needs

- **A test that fails without it**, for a change in behaviour. The backend tests run the real graph, tools, database and retrieval with a scripted model in place of an LLM. Follow that: no test calls a paid model.
- **The docs in the same pull request.** The README and `docs/` state only what the code does, and every measured figure has what it does not show next to it. Keep it that way.
- **Rules in code.** If a customer could talk the model out of it, it does not belong in a prompt.
- **No secrets, and no real customer data.** The demo's accounts and PINs are invented and public on purpose.

A change to a prompt, to the judge or to retrieval can pass every test and still make the agent worse. If you can, run the evals in [docs/evals.md](docs/evals.md) before and after, and put both results in the pull request. They need a model key and cost a few cents.

## Where things are

[docs/how-it-works.md](docs/how-it-works.md#where-things-are-in-the-code) has the layout. [ARCHITECTURE.md](ARCHITECTURE.md) says why it is built this way, which is worth reading before a change that crosses parts.

## License

By contributing you agree that your contribution is licensed under the [MIT License](LICENSE).

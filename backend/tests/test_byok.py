"""Bring your own key: a deployment with no keys of its own, where visitors send theirs.

The providers are stand-ins behind an httpx transport, see fake_providers.py. The settings copy
used here keeps the server's own keys in it, which a real BYOK deployment drops when its
settings load: every test then also shows that nothing on the way reaches for them.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json

import pytest
import uvicorn
from agent_harness import REFUND_QUESTION, runtime
from fake_providers import DEEPGRAM_KEY, OPENAI_KEY, OPENROUTER_KEY, FakeProviders
from langchain_core.messages import HumanMessage
from psycopg import sql
from pydantic import SecretStr
from test_ws import ORIGIN, Client
from voice_harness import Caller, speech  # noqa: F401  (speech is a fixture)

from supportagent.api.app import create_app
from supportagent.api.protocol import KeysSet
from supportagent.byok import Accepted, Clients, KeyChecker, Refused, session_runtime
from supportagent.config import ModelSettings, Settings, get_settings
from supportagent.llm.client import ResilientLLM
from supportagent.llm.errors import LLMUnavailable
from supportagent.runtime import NoKeyModel

SERVER_KEY = "test-openrouter-key-of-the-server"
SERVER_SPEECH_KEY = "test-deepgram-key-of-the-server"
GEMMA_ROUTE = {"only": ["crusoe", "friendli"], "sort": "latency"}
NOT_READY = {
    "ready": False,
    "provider": None,
    "agent_model": None,
    "fallback_model": None,
    "judge_model": None,
    "reranker": None,
    "voice": False,
    "credit_usd": None,
    "notes": [],
}


def byok_settings(**more) -> Settings:
    return get_settings().model_copy(
        update={
            "byok": True,
            "allowed_origins": [ORIGIN],
            "fault_injection": True,
            "openrouter_api_key": SecretStr(SERVER_KEY),
            "deepgram_api_key": SecretStr(SERVER_SPEECH_KEY),
            "llm": ModelSettings(
                model="google/gemma-4-31b-it",
                extra_body={"provider": GEMMA_ROUTE},
                input_price=0.14,
                output_price=0.4,
            ),
            "fallback": ModelSettings(model="openai/gpt-6-luna", input_price=0.1, output_price=0.5),
            "judge": ModelSettings(
                model="google/gemini-3.6-flash", input_price=0.75, output_price=3.75
            ),
            "rerank_model": "openrouter:cohere/rerank-5-pro",
            "gate_low": -0.2,
            "gate_high": 0.5,
            "gate_gap": 1.5,
            "byok_providers": None,
            "daily_budget_usd": None,
            **more,
        }
    )


@pytest.fixture
async def serve_byok(pool, retriever):
    """Start a BYOK app on a free port, its providers behind the given stand-ins."""
    running = []

    async def start(providers: FakeProviders, **overrides):
        rt = runtime(pool, retriever, NoKeyModel(), capture_prompts=True)
        client = providers.client()
        app = create_app(rt, byok_settings(**overrides), byok_clients=Clients(client, client))
        config = uvicorn.Config(
            app, host="127.0.0.1", port=0, log_level="error", proxy_headers=False
        )
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve())
        while not server.started:  # noqa: ASYNC110  (uvicorn has no event for it)
            await asyncio.sleep(0.01)
        running.append((server, task, client))
        port = server.servers[0].sockets[0].getsockname()[1]
        return rt, f"127.0.0.1:{port}"

    yield start
    for server, task, client in running:
        server.should_exit = True
        await task
        await client.aclose()


async def _tables_holding(conn, text: str) -> list[str]:
    """Every table of the database with a row whose text contains `text`."""
    cur = await conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
    )
    names = [row["table_name"] for row in await cur.fetchall()]
    found = []
    for name in names:
        query = sql.SQL("SELECT count(*) AS n FROM {} t WHERE t::text LIKE %s").format(
            sql.Identifier(name)
        )
        cur = await conn.execute(query, (f"%{text}%",))
        if (await cur.fetchone())["n"]:
            found.append(name)
    return found


async def test_a_conversation_runs_on_the_visitors_key_and_never_on_the_servers(serve_byok, pool):
    providers = FakeProviders()
    _, address = await serve_byok(providers)
    client = await Client.open(address)
    ready = client.ready
    assert (ready["byok"], ready["keys"], ready["voice"]) == (True, None, False)
    assert [p["id"] for p in ready["providers"]] == ["openrouter", "openai", "groq"]
    openrouter = ready["providers"][0]
    assert openrouter["agent_model"] == "google/gemma-4-31b-it"
    assert openrouter["judge_model"] == "google/gemini-3.6-flash"
    assert openrouter["hosted_reranker"] and openrouter["measured"]

    # Without a key nothing runs, and the message is handed back by its ID.
    await client.say("Hello", client_id="m1")
    refused = await client.until("error")
    assert (refused["code"], refused["client_id"]) == ("keys_needed", "m1")

    await client.send(type="keys.set", provider="openrouter", api_key="test-openrouter-key-wrong")
    status = await client.until("keys.status")
    assert status["problems"] == ["OpenRouter did not accept this key."]
    assert status["state"] == NOT_READY

    # A key as pasted, with a space and a line break around it.
    await client.send(type="keys.set", provider="openrouter", api_key=f" {OPENROUTER_KEY}\n")
    status = await client.until("keys.status")
    assert status["problems"] == []
    assert status["state"] == {
        "ready": True,
        "provider": "openrouter",
        "agent_model": "google/gemma-4-31b-it",
        "fallback_model": "openai/gpt-6-luna",
        "judge_model": "google/gemini-3.6-flash",
        "reranker": "hosted",
        "voice": False,
        "credit_usd": 4.5,
        "notes": [],
    }
    checked = len(providers.seen)

    await client.say(REFUND_QUESTION, client_id="m2")
    finished = await client.until("turn.finished")
    answer = next(e for e in client.events if e["type"] == "assistant.message")
    assert finished["outcome"] == "answered" and "14 days" in answer["text"]
    assert finished["cost_usd"] > 0

    # Every request of the turn went to OpenRouter on the visitor's key: the agent's calls with
    # the routing the deployment set for its model, the search's rerank, the judge's call.
    turn = providers.seen[checked:]
    assert {(s.path, s.auth) for s in turn} == {
        ("/api/v1/chat/completions", f"Bearer {OPENROUTER_KEY}"),
        ("/api/v1/rerank", f"Bearer {OPENROUTER_KEY}"),
    }
    agent = [s.body for s in turn if s.body and "tools" in s.body]
    assert agent[0]["model"] == "google/gemma-4-31b-it" and agent[0]["provider"] == GEMMA_ROUTE
    assert any("response_format" in (s.body or {}) for s in turn)  # the judge's call
    # The server's own keys never left it, and the visitor's is nowhere it could stay.
    sent = json.dumps([dataclasses.asdict(s) for s in providers.seen])
    assert SERVER_KEY not in sent and SERVER_SPEECH_KEY not in sent
    assert OPENROUTER_KEY not in json.dumps(client.events)
    async with pool.connection() as conn:
        assert await _tables_holding(conn, OPENROUTER_KEY) == []


async def test_a_key_the_provider_refuses_later_fails_the_turn_with_its_status(serve_byok):
    providers = FakeProviders()
    _, address = await serve_byok(providers)
    client = await Client.open(address)
    await client.send(type="keys.set", provider="openrouter", api_key=OPENROUTER_KEY)
    assert (await client.until("keys.status"))["state"]["ready"]

    providers.revoked = True  # at OpenRouter, after the check
    await client.say("Hello", client_id="m1")
    failed = await client.until("turn.failed")
    # The agent's model and its fallback both refused. The page can tell the visitor it is the
    # key, and the turn can be picked up once the key is replaced.
    assert (failed["code"], failed["status"], failed["retryable"]) == ("llm_unavailable", 401, True)


async def test_keys_hold_for_every_window_of_a_conversation_until_one_forgets_them(serve_byok):
    _, address = await serve_byok(FakeProviders())
    first = await Client.open(address)
    await first.send(type="keys.set", provider="openrouter", api_key=OPENROUTER_KEY)
    assert (await first.until("keys.status"))["state"]["ready"]

    second = await Client.open(address, session_id=first.ready["session_id"])
    assert second.ready["keys"]["ready"] and second.ready["keys"]["provider"] == "openrouter"

    await second.send(type="keys.clear")
    assert (await first.until("keys.status"))["state"] == NOT_READY
    assert (await second.until("keys.status"))["state"] == NOT_READY
    await first.say("Hello", client_id="m1")
    assert (await first.until("error"))["code"] == "keys_needed"


async def test_a_page_that_comes_back_is_not_counted_against_the_limit_on_key_checks(serve_byok):
    providers = FakeProviders()
    _, address = await serve_byok(providers, byok_checks_per_hour=2)
    # A page sends its keys again on every connection. The server checked them once.
    for _ in range(3):
        client = await Client.open(address)
        await client.send(type="keys.set", provider="openrouter", api_key=OPENROUTER_KEY)
        assert (await client.until("keys.status"))["problems"] == []
        await client.ws.close()
    assert len(providers.to("/api/v1/key")) == 1

    # Keys it has not seen are checked, and counted, until the address has used its hour.
    client = await Client.open(address)
    for wrong in ("test-openrouter-key-wrong-1", "test-openrouter-key-wrong-2"):
        await client.send(type="keys.set", provider="openrouter", api_key=wrong)
        last = await client.until("keys.status")
    assert last["problems"] == [
        "Too many keys were checked from your address in the last hour. Try again later."
    ]
    assert len(providers.to("/api/v1/key")) == 2


async def test_voice_runs_on_the_visitors_deepgram_key_and_needs_one(serve_byok, speech):  # noqa: F811
    _, address = await serve_byok(
        FakeProviders(), deepgram_base_url=speech.url, voice_greeting=False
    )
    caller = await Caller.open(address)
    await caller.send(type="voice.start", attempt="a1")
    refused = await caller.until("error")
    assert (refused["code"], refused["client_id"]) == ("voice_unavailable", "a1")
    assert "Deepgram key" in refused["message"]

    await caller.send(
        type="keys.set", provider="openrouter", api_key=OPENROUTER_KEY, deepgram_key=DEEPGRAM_KEY
    )
    assert (await caller.until("keys.status"))["state"]["voice"] is True
    await caller.call()
    await speech.ear()
    assert speech.keys and set(speech.keys) == {f"Token {DEEPGRAM_KEY}"}


def _request(**fields) -> KeysSet:
    return KeysSet.model_validate({"type": "keys.set", **fields})


@pytest.fixture
async def checker():
    providers = FakeProviders()
    async with providers.client() as client:
        yield KeyChecker(byok_settings(), Clients(client, client)), providers


@pytest.mark.parametrize(
    ("fields", "problems"),
    [
        ({"provider": "anthropic"}, ["Pick a provider from the list."]),
        ({"agent_model": "acme/nothing"}, ["OpenRouter has no model called acme/nothing."]),
        (
            {"agent_model": "acme/talker"},
            ["acme/talker takes no tool calls on OpenRouter, and the agent works through tools."],
        ),
        (
            {"judge_model": "a judge, please"},
            ["The judge model's name has characters no model name has."],
        ),
        ({"deepgram_key": "test-deepgram-key-wrong"}, ["Deepgram did not accept this key."]),
        (
            {"provider": "openai", "api_key": "test-openai-key-wrong"},
            ["OpenAI did not accept this key."],
        ),
        (
            {"provider": "openai", "api_key": OPENAI_KEY, "agent_model": "gpt-9"},
            ["OpenAI has no model called gpt-9 for this key."],
        ),
    ],
)
async def test_keys_that_would_not_work_are_turned_down_before_any_turn(checker, fields, problems):
    keys, _ = checker
    request = _request(**{"provider": "openrouter", "api_key": OPENROUTER_KEY, **fields})
    assert await keys.check(request) == Refused(problems)


async def test_a_key_without_credit_for_its_models_is_turned_down_at_the_check(checker):
    keys, providers = checker
    providers.credit = 0.0
    refused = await keys.check(_request(provider="openrouter", api_key=OPENROUTER_KEY))
    assert refused == Refused(["This key has no credit left on OpenRouter."])

    # An account that has bought no credit finds out when a paid model is asked for.
    providers.credit, providers.free_tier = None, True
    refused = await keys.check(_request(provider="openrouter", api_key=OPENROUTER_KEY))
    assert refused == Refused(
        [
            "Your OpenRouter account has no credit for google/gemma-4-31b-it.",
            "Your OpenRouter account has no credit for google/gemini-3.6-flash.",
        ]
    )
    free = "acme/free:free"
    accepted = await keys.check(
        _request(provider="openrouter", api_key=OPENROUTER_KEY, agent_model=free, judge_model=free)
    )
    assert isinstance(accepted, Accepted) and accepted.state.credit_usd is None
    assert accepted.setup.judge.json_schema is False  # OpenRouter lists no JSON mode for it
    assert any("The judge is the agent's own model" in note for note in accepted.state.notes)


async def test_models_that_turn_down_the_requests_this_app_makes_are_found_at_the_check(checker):
    keys, providers = checker
    providers.chat_status = 400
    refused = await keys.check(_request(provider="openrouter", api_key=OPENROUTER_KEY))
    assert refused == Refused(
        [
            "OpenRouter turned down a test request to google/gemma-4-31b-it (HTTP 400). "
            "The agent needs a model that takes tool calls.",
            "OpenRouter turned down a test request to google/gemini-3.6-flash (HTTP 400). "
            "The judge needs a model that can answer in JSON.",
        ]
    )
    # The test requests are the real kind: the agent's with a tool, the judge's under its
    # schema, both on the visitor's key and with the deployment's routing for its model.
    tried = providers.to("/chat/completions")
    assert {s.auth for s in tried} == {f"Bearer {OPENROUTER_KEY}"}
    agent = next(s.body for s in tried if s.body["model"] == "google/gemma-4-31b-it")
    assert agent["tools"] and agent["provider"] == GEMMA_ROUTE
    judge = next(s.body for s in tried if s.body["model"] == "google/gemini-3.6-flash")
    assert judge["response_format"]["json_schema"]["name"] == "verdict"


async def test_another_provider_gets_the_local_reranker_and_no_prices(checker, pool, retriever):
    keys, providers = checker
    accepted = await keys.check(_request(provider="openai", api_key=OPENAI_KEY))
    assert isinstance(accepted, Accepted)
    setup = accepted.setup
    assert (setup.agent.model, setup.judge.model) == ("gpt-6-luna", "gpt-6.1-terra")
    assert setup.agent.base_url == "https://api.openai.com/v1"
    assert setup.agent.api_key.get_secret_value() == OPENAI_KEY
    assert setup.agent.input_price is None and setup.fallback is None
    assert (setup.reranker, accepted.state.reranker) == (None, "local")
    assert any("not been measured" in note for note in accepted.state.notes)
    # The test requests went to Chat Completions, which is what this app reads, and without
    # the temperature that OpenAI's reasoning models do not take.
    tried = [s for s in providers.seen if s.host == "api.openai.com" and s.method == "POST"]
    assert len(tried) == 2 and {s.path for s in tried} == {"/v1/chat/completions"}
    assert not any("temperature" in s.body for s in tried)

    base = runtime(pool, retriever, NoKeyModel())
    keyed = session_runtime(base, byok_settings(), setup, keys.clients)
    assert keyed.retriever is base.retriever and keyed.gate is base.gate
    assert keyed.pool is base.pool and keyed.graph is base.graph
    assert [model.name for model in keyed.llm.models] == ["gpt-6-luna"]


async def test_the_reranker_of_a_conversation_on_openrouter_carries_the_visitors_key(
    checker, pool, retriever
):
    keys, providers = checker
    accepted = await keys.check(_request(provider="openrouter", api_key=OPENROUTER_KEY))
    assert accepted.setup.reranker == "cohere/rerank-5-pro"
    base = runtime(pool, retriever, NoKeyModel())
    keyed = session_runtime(base, byok_settings(), accepted.setup, keys.clients)
    assert keyed.retriever.embedder is base.retriever.embedder
    scores = await keyed.retriever.reranker.score("refunds", ["a", "b"])
    assert scores[0] > 0 > scores[1]
    assert providers.to("/rerank")[-1].auth == f"Bearer {OPENROUTER_KEY}"
    assert (keyed.gate.low, keyed.gate.high, keyed.gate.gap) == (-0.2, 0.5, 1.5)


async def test_a_check_is_remembered_without_the_keys_and_only_for_the_same_keys(checker):
    keys, providers = checker
    request = _request(provider="openrouter", api_key=OPENROUTER_KEY, deepgram_key=DEEPGRAM_KEY)
    first = await keys.check(request)
    asked = len(providers.seen)
    again = keys.remembered(request)
    assert isinstance(again, Accepted) and again.state == first.state
    assert len(providers.seen) == asked
    assert again.setup.api_key.get_secret_value() == OPENROUTER_KEY
    assert again.setup.deepgram_key.get_secret_value() == DEEPGRAM_KEY
    # What is held between two checks holds no key, of either kind.
    held = repr(list(keys._remembered.values()))
    assert OPENROUTER_KEY not in held and DEEPGRAM_KEY not in held
    assert (
        keys.remembered(_request(provider="openrouter", api_key="test-openrouter-key-other"))
        is None
    )


def test_a_byok_deployment_drops_its_own_keys_and_budgets_when_its_settings_load():
    settings = Settings(
        database_url="postgresql://localhost/x",
        byok=True,
        openrouter_api_key="test-openrouter-key-own",
        deepgram_api_key="test-deepgram-key-own",
        llm={"model": "google/gemma-4-31b-it", "api_key": "test-model-key-own"},
        judge={"model": "google/gemini-3.6-flash"},
        daily_budget_usd=1.0,
    )
    assert settings.openrouter_api_key is None and settings.deepgram_api_key is None
    assert settings.llm.api_key is None and settings.llm.model == "google/gemma-4-31b-it"
    assert settings.daily_budget_usd is None and settings.daily_speech_budget_usd is None
    with pytest.raises(ValueError, match="EMBED_MODEL"):
        Settings(database_url="postgresql://localhost/x", byok=True, embed_model="openrouter:x/y")


async def test_a_model_with_no_key_behind_it_refuses_every_call():
    with pytest.raises(LLMUnavailable) as raised:
        await ResilientLLM([NoKeyModel()]).complete([HumanMessage("hi")])
    assert [failure.reason for failure in raised.value.failures] == ["rejected"]

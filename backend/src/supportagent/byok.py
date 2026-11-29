"""Bring your own key: each visitor runs the agent on their own model and speech keys.

With BYOK=true the deployment holds no key of its own, see `Settings.byok`. A visitor picks a
chat provider from the list here and sends a key for it, and a Deepgram key if they want voice.
This module checks the keys with their providers and builds the conversation's models on them:
the agent and its fallback, the judge, and on OpenRouter the hosted reranker. Nothing a visitor
does is billed to whoever runs the deployment, except the server itself.

What happens to a key:

- It arrives in a `keys.set` message on the page's WebSocket and lives in this process's memory,
  in the models of the conversation's hub. The hub is let go once no page has the conversation
  open and no turn of it runs, and the keys go with it. A page that comes back sends them again.
- It is sent to the provider it was given for and nowhere else. A visitor picks a provider from
  the server's list and cannot give an address: the server makes the requests, and an address a
  visitor chose could aim them at the server's own network.
- It is never written to the database, an event, a trace or a log. What the server says back
  names the provider and the models. A check is remembered for a few minutes, without the keys,
  under a digest of the request keyed by a secret that exists only in this process's memory.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from pydantic import SecretStr

from supportagent.agent.context import Gate
from supportagent.agent.judge import (
    VERDICT_SCHEMA,
    JudgeError,
    LLMJudge,
    parse_verdict,
    request_messages,
)
from supportagent.api.protocol import KeysSet
from supportagent.config import ByokProvider, ModelSettings, Settings
from supportagent.events import KeyState, ProviderOption
from supportagent.kb.factory import HOSTED
from supportagent.kb.hosted import HostedReranker
from supportagent.kb.retrieval import Retriever
from supportagent.llm.client import LLMPolicy, ResilientLLM
from supportagent.llm.errors import Failure, LLMUnavailable
from supportagent.llm.openai_model import OpenAIChatModel
from supportagent.runtime import Runtime, build_model, llm_policy

logger = logging.getLogger(__name__)

# The providers a visitor may choose, unless BYOK_PROVIDERS names others. OpenRouter is where
# this project's evals ran. On it the agent and the judge default to the models of LLM__MODEL and
# JUDGE__MODEL. The suggestions for the others are their own model names for models that took
# part in the bake-off or are their fastest, and have not been measured here.
PROVIDERS: tuple[ByokProvider, ...] = (
    ByokProvider(
        id="openrouter",
        label="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        key_url="https://openrouter.ai/settings/keys",
        openrouter=True,
        measured=True,
    ),
    ByokProvider(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        key_url="https://platform.openai.com/api-keys",
        agent_model="gpt-6-luna",
        judge_model="gpt-6.1-terra",
        # OpenRouter lists no temperature for either, and OpenAI's API has refused one for its
        # reasoning models before.
        temperature=None,
    ),
    ByokProvider(
        id="groq",
        label="Groq",
        base_url="https://api.groq.com/openai/v1",
        key_url="https://console.groq.com/keys",
        agent_model="openai/gpt-oss-120b",
        judge_model="llama-3.3-70b-versatile",
        judge_json_schema=False,
    ),
)

# What a model name may look like. It goes into requests as a JSON string, so this is not about
# escaping: a name with other characters is a paste gone wrong, and says so before any request.
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")


def providers(settings: Settings) -> list[ByokProvider]:
    """The providers a visitor may choose, with OpenRouter's suggestions from the settings."""
    listed = settings.byok_providers or list(PROVIDERS)
    out = []
    for provider in listed:
        if provider.openrouter:
            agent = provider.agent_model or (settings.llm.model if settings.llm else "")
            judge = provider.judge_model or (settings.judge.model if settings.judge else "")
            provider = provider.model_copy(update={"agent_model": agent, "judge_model": judge})
        out.append(provider)
    return out


def options(settings: Settings) -> list[ProviderOption]:
    """The providers as the page offers them."""
    hosted = settings.rerank_model.startswith(HOSTED)
    return [
        ProviderOption(
            id=p.id,
            label=p.label,
            key_url=p.key_url,
            agent_model=p.agent_model,
            judge_model=p.judge_model,
            hosted_reranker=hosted and p.openrouter,
            measured=p.measured,
        )
        for p in providers(settings)
    ]


@dataclass(frozen=True)
class Setup:
    """What a conversation's models are built from. It holds keys: never send it or log it.

    The keys are SecretStr in here, and a repr of this shows them as stars.
    """

    provider: ByokProvider
    api_key: SecretStr
    agent: ModelSettings
    fallback: ModelSettings | None
    judge: ModelSettings
    reranker: str | None  # a hosted reranker at the provider, by its model name. None: local
    deepgram_key: SecretStr | None


@dataclass(frozen=True)
class Accepted:
    setup: Setup
    state: KeyState


@dataclass(frozen=True)
class Refused:
    problems: list[str]


@dataclass(frozen=True)
class _Verdict:
    """What a check found, with no key in it, so that it can be remembered."""

    provider: ByokProvider
    agent: ModelSettings
    fallback: ModelSettings | None
    judge: ModelSettings
    reranker: str | None
    state: KeyState

    def with_keys(self, request: KeysSet) -> Setup:
        key = _trimmed(request.api_key)
        speech = (
            _trimmed(request.deepgram_key) if request.deepgram_key and self.state.voice else None
        )
        return Setup(
            provider=self.provider,
            api_key=key,
            agent=self.agent.model_copy(update={"api_key": key}),
            fallback=self.fallback.model_copy(update={"api_key": key}) if self.fallback else None,
            judge=self.judge.model_copy(update={"api_key": key}),
            reranker=self.reranker,
            deepgram_key=speech,
        )


def _trimmed(secret: SecretStr) -> SecretStr:
    """A key without the spaces and line breaks a paste brings along."""
    return SecretStr(secret.get_secret_value().strip())


@dataclass(frozen=True)
class _Listed:
    """One model of OpenRouter's public list: its price and what a request to it may ask for."""

    input_price: float | None  # dollars per million tokens
    output_price: float | None
    tools: bool
    json_schema: bool


def _per_million(value: Any) -> float | None:
    """A price per token, as OpenRouter writes it, in dollars per million. A negative price
    means that it varies, which is no price to count with."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price * 1_000_000 if price >= 0 else None


@dataclass(frozen=True)
class Clients:
    """The HTTP clients that carry visitors' requests: model calls, and the quick ones, which are
    key checks and reranking. They are shared by every conversation. A key travels in the
    headers of a request, never in a client."""

    chat: httpx.AsyncClient
    quick: httpx.AsyncClient

    @classmethod
    def open(cls) -> Clients:
        return cls(
            chat=httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0)),
            quick=httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=5.0)),
        )

    async def aclose(self) -> None:
        await self.chat.aclose()
        await self.quick.aclose()


class KeyChecker:
    """Checks a visitor's keys with their providers, before a conversation runs on them."""

    CATALOG_S = 3600.0  # OpenRouter's list of models is read at most this often
    REMEMBER_S = 600.0  # keys that passed are taken without a new check for this long
    REMEMBER_REFUSED_S = 60.0  # and keys that did not pass are turned down without one
    REMEMBERED = 1024  # checks remembered at most, the oldest forgotten first

    def __init__(
        self, settings: Settings, clients: Clients, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.clients = clients
        self.providers = providers(settings)
        self._settings = settings
        self._clock = clock
        self._by_id = {provider.id: provider for provider in self.providers}
        self._salt = secrets.token_bytes(32)
        self._remembered: OrderedDict[bytes, tuple[float, _Verdict | Refused]] = OrderedDict()
        self._catalog: tuple[float, dict[str, _Listed]] | None = None
        self._catalog_lock = asyncio.Lock()

    def _digest(self, request: KeysSet) -> bytes:
        material = json.dumps(
            [
                request.provider,
                request.api_key.get_secret_value(),
                request.agent_model.strip(),
                request.judge_model.strip(),
                request.deepgram_key.get_secret_value() if request.deepgram_key else None,
            ]
        )
        return hmac.new(self._salt, material.encode(), hashlib.sha256).digest()

    def remembered(self, request: KeysSet) -> Accepted | Refused | None:
        """The outcome of a recent check of these keys, or None when a check has to be made."""
        digest = self._digest(request)
        found = self._remembered.get(digest)
        if found is None:
            return None
        expires, outcome = found
        if self._clock() >= expires:
            del self._remembered[digest]
            return None
        return (
            outcome
            if isinstance(outcome, Refused)
            else Accepted(outcome.with_keys(request), outcome.state)
        )

    def _remember(self, request: KeysSet, outcome: _Verdict | Refused) -> None:
        lasts = self.REMEMBER_S if isinstance(outcome, _Verdict) else self.REMEMBER_REFUSED_S
        digest = self._digest(request)
        self._remembered[digest] = (self._clock() + lasts, outcome)
        self._remembered.move_to_end(digest)
        while len(self._remembered) > self.REMEMBERED:
            self._remembered.popitem(last=False)

    async def check(self, request: KeysSet) -> Accepted | Refused:
        """Check the keys with their providers, and say what the conversation would run on.

        Every key of the request has to pass. A Deepgram key that fails turns the request down
        with the reason, so a visitor never finds out mid-conversation that voice will not come.
        """
        provider = self._by_id.get(request.provider)
        if provider is None:
            return Refused(["Pick a provider from the list."])
        agent = request.agent_model.strip() or provider.agent_model
        judge = request.judge_model.strip() or provider.judge_model
        problems = []
        for role, name in (("agent", agent), ("judge", judge)):
            if not name:
                problems.append(f"Name a model for the {role}.")
            elif not _MODEL_NAME.fullmatch(name):
                problems.append(f"The {role} model's name has characters no model name has.")
        if problems:
            return Refused(problems)
        key = request.api_key.get_secret_value().strip()
        speech_key = (
            request.deepgram_key.get_secret_value().strip() if request.deepgram_key else None
        )
        if provider.openrouter:
            chat_check = self._openrouter(provider, key, agent, judge)
        else:
            chat_check = self._compatible(provider, key, agent, judge)
        chat, speech = await asyncio.gather(chat_check, self._deepgram(speech_key))
        problems = (chat.problems if isinstance(chat, Refused) else []) + speech
        if not problems:
            assert isinstance(chat, _Verdict)
            problems = await self._try_models(chat.with_keys(request))
        outcome: _Verdict | Refused
        if problems:
            outcome = Refused(problems)
        else:
            assert isinstance(chat, _Verdict)
            state = chat.state.model_copy(update={"voice": speech_key is not None})
            outcome = dataclasses.replace(chat, state=state)
        self._remember(request, outcome)
        if isinstance(outcome, Refused):
            return outcome
        return Accepted(outcome.with_keys(request), outcome.state)

    async def _try_models(self, setup: Setup) -> list[str]:
        """Send each model one short request of the kind it will get, on the visitor's key.

        A key that works and a model that exists can still fail every turn: an account without
        credit for that model, a model that takes no tool calls, one that refuses a parameter
        this app sends, a judge that does not answer in JSON. A request of the real kind finds
        all of those before the visitor's first question, for a fraction of a cent.
        """
        label = setup.provider.label
        settings = self._settings
        found = await asyncio.gather(
            self._try(build_model(settings, setup.agent, self.clients.chat), label, "agent"),
            self._try(build_model(settings, setup.judge, self.clients.chat), label, "judge"),
        )
        return list(dict.fromkeys(problem for problems in found for problem in problems))

    async def _try(self, model: OpenAIChatModel, label: str, role: str) -> list[str]:
        llm = ResilientLLM([model], policy=_TRIAL)
        try:
            if role == "agent":
                await llm.complete(_AGENT_TRIAL, tools=[connection_test])
            else:
                result = await llm.complete(
                    request_messages(**_JUDGE_TRIAL),
                    purpose="judge",
                    stream_text=False,
                    json_schema=VERDICT_SCHEMA,
                )
                parse_verdict(str(result.message.text))
        except LLMUnavailable as exc:
            return [_turned_down(exc.failures[-1], label, model.name, role)]
        except JudgeError:
            return [
                f"{model.name} did not answer the judge's test in the JSON it needs. "
                "Pick another model for the judge."
            ]
        except Exception:
            # A reply this app cannot read at all, from a provider that says it speaks OpenAI's
            # API. The traceback is for the log. It holds no key: the key is in no message.
            logger.warning("a test request to %s at %s failed", model.name, label, exc_info=True)
            return [
                f"{label} answered a test request to {model.name} in a way this app cannot read."
            ]
        return []

    async def _get(self, url: str, headers: dict[str, str] | None = None) -> tuple[int | None, Any]:
        """The status and JSON body of a GET. The status is None when the host was not reached."""
        try:
            response = await self.clients.quick.get(url, headers=headers or {})
        except httpx.HTTPError:
            return None, None
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None

    async def _listed(self, provider: ByokProvider) -> dict[str, _Listed] | None:
        """OpenRouter's public list of models, read again once it is an hour old. None when it
        cannot be read: the check then goes on without it."""
        async with self._catalog_lock:
            if self._catalog is not None and self._clock() < self._catalog[0]:
                return self._catalog[1]
            status, body = await self._get(f"{provider.base_url.rstrip('/')}/models")
            if (
                status != 200
                or not isinstance(body, dict)
                or not isinstance(body.get("data"), list)
            ):
                return None
            models = {}
            for item in body["data"]:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                pricing = item.get("pricing") or {}
                params = set(item.get("supported_parameters") or [])
                models[item["id"]] = _Listed(
                    input_price=_per_million(pricing.get("prompt")),
                    output_price=_per_million(pricing.get("completion")),
                    tools="tools" in params,
                    json_schema=bool(params & {"response_format", "structured_outputs"}),
                )
            self._catalog = (self._clock() + self.CATALOG_S, models)
            return models

    def _spec(
        self,
        provider: ByokProvider,
        name: str,
        template: ModelSettings | None,
        listed: _Listed | None,
        *,
        judge: bool = False,
    ) -> ModelSettings:
        """The settings of one model on the visitor's provider, without the key.

        The model the deployment names for a slot keeps its settings: its provider routing and
        its prices are what was measured. Any other model on OpenRouter takes its price from
        OpenRouter's list. A model elsewhere has no price, and its calls report no cost.
        """
        if provider.openrouter and template is not None and template.model == name:
            return template.model_copy(update={"base_url": provider.base_url, "api_key": None})
        schema = (
            (listed.json_schema if listed else True)
            if provider.openrouter
            else provider.judge_json_schema
        )
        return ModelSettings(
            model=name,
            base_url=provider.base_url,
            json_schema=schema if judge else True,
            temperature=provider.temperature,
            input_price=listed.input_price if listed else None,
            output_price=listed.output_price if listed else None,
        )

    async def _openrouter(
        self, provider: ByokProvider, key: str, agent: str, judge: str
    ) -> _Verdict | Refused:
        settings = self._settings
        (status, body), catalog = await asyncio.gather(
            self._get(f"{provider.base_url.rstrip('/')}/key", {"Authorization": f"Bearer {key}"}),
            self._listed(provider),
        )
        info = body.get("data") if status == 200 and isinstance(body, dict) else None
        if status in (401, 403):
            return Refused(["OpenRouter did not accept this key."])
        if not isinstance(info, dict):
            reached = "answered the check with an error" if status else "could not be reached"
            return Refused([f"OpenRouter {reached}, so the key could not be checked. Try again."])
        problems, notes = [], []
        left = info.get("limit_remaining")
        credit = (
            float(left) if isinstance(left, int | float) and not isinstance(left, bool) else None
        )
        if credit is not None and credit <= 0:
            problems.append("This key has no credit left on OpenRouter.")
        listed: dict[str, _Listed] = catalog or {}
        if catalog is None:
            notes.append(
                "OpenRouter's list of models could not be read, so the models were not checked "
                "and the drawer may show no cost."
            )
        else:
            if agent not in listed:
                problems.append(f"OpenRouter has no model called {agent}.")
            elif not listed[agent].tools:
                problems.append(
                    f"{agent} takes no tool calls on OpenRouter, and the agent works through tools."
                )
            if judge not in listed:
                problems.append(f"OpenRouter has no model called {judge}.")
        if problems:
            return Refused(problems)
        fallback = None
        spec = settings.fallback
        if spec is not None and spec.model != agent and (catalog is None or spec.model in listed):
            fallback = self._spec(provider, spec.model, spec, listed.get(spec.model))
        hosted = settings.rerank_model.startswith(HOSTED)
        return self._verdict(
            provider,
            agent=self._spec(provider, agent, settings.llm, listed.get(agent)),
            fallback=fallback,
            judge=self._spec(provider, judge, settings.judge, listed.get(judge), judge=True),
            reranker=settings.rerank_model.removeprefix(HOSTED) if hosted else None,
            credit=credit,
            notes=notes,
        )

    async def _compatible(
        self, provider: ByokProvider, key: str, agent: str, judge: str
    ) -> _Verdict | Refused:
        """A provider with an OpenAI-compatible API: its list of models proves the key works."""
        status, body = await self._get(
            f"{provider.base_url.rstrip('/')}/models", {"Authorization": f"Bearer {key}"}
        )
        if status in (401, 403):
            return Refused([f"{provider.label} did not accept this key."])
        if status != 200:
            reached = "answered the check with an error" if status else "could not be reached"
            return Refused(
                [f"{provider.label} {reached}, so the key could not be checked. Try again."]
            )
        data = body.get("data") if isinstance(body, dict) else None
        names = {item.get("id") for item in data or [] if isinstance(item, dict)}
        problems = [
            f"{provider.label} has no model called {name} for this key."
            for name in dict.fromkeys((agent, judge))
            if names and name not in names
        ]
        if problems:
            return Refused(problems)
        notes = [
            f"{provider.label} has not been measured on this demo, and it reports no prices, so "
            "the drawer shows no cost.",
        ]
        return self._verdict(
            provider,
            agent=self._spec(provider, agent, None, None),
            fallback=None,
            judge=self._spec(provider, judge, None, None, judge=True),
            reranker=None,
            credit=None,
            notes=notes,
        )

    def _verdict(
        self,
        provider: ByokProvider,
        *,
        agent: ModelSettings,
        fallback: ModelSettings | None,
        judge: ModelSettings,
        reranker: str | None,
        credit: float | None,
        notes: list[str],
    ) -> _Verdict:
        if agent.model == judge.model:
            notes.append(
                "The judge is the agent's own model, so it tends to pass the agent's mistakes. "
                "A different model checks better."
            )
        if reranker is None and self._settings.rerank_model.startswith(HOSTED):
            notes.append(
                "Help center search uses a small reranker on the server with this provider. It "
                "tells answerable questions from unanswerable ones less well than the one used "
                "with OpenRouter. Every answer is still checked."
            )
        state = KeyState(
            ready=True,
            provider=provider.id,
            agent_model=agent.model,
            fallback_model=fallback.model if fallback else None,
            judge_model=judge.model,
            reranker="hosted" if reranker else "local",
            credit_usd=credit,
            notes=notes,
        )
        return _Verdict(provider, agent, fallback, judge, reranker, state)

    async def _deepgram(self, key: str | None) -> list[str]:
        """Problems with a Deepgram key: none when it works, or when there is no key."""
        if key is None:
            return []
        base = self._settings.deepgram_base_url.rstrip("/")
        base = base.replace("wss://", "https://", 1).replace("ws://", "http://", 1)
        status, _ = await self._get(f"{base}/v1/projects", {"Authorization": f"Token {key}"})
        if status == 200:
            return []
        if status in (401, 403):
            return ["Deepgram did not accept this key."]
        reached = "answered the check with an error" if status else "could not be reached"
        return [f"Deepgram {reached}, so its key could not be checked. Try again."]


def session_runtime(base: Runtime, settings: Settings, setup: Setup, clients: Clients) -> Runtime:
    """One conversation's runtime: the deployment's, with every model on the visitor's keys."""
    shared = {"capture_prompts": settings.capture_prompts, "policy": llm_policy(settings)}
    models = [build_model(settings, setup.agent, clients.chat)]
    if setup.fallback is not None:
        models.append(build_model(settings, setup.fallback, clients.chat))
    judge = LLMJudge(ResilientLLM([build_model(settings, setup.judge, clients.chat)], **shared))
    retriever, gate = base.retriever, base.gate
    if setup.reranker is not None:
        reranker = HostedReranker(
            setup.reranker,
            api_key=setup.api_key.get_secret_value(),
            base_url=setup.provider.base_url,
            client=clients.quick,
        )
        retriever = Retriever(base.retriever.embedder, reranker)
        gate = Gate(low=settings.gate_low, high=settings.gate_high, gap=settings.gate_gap)
    return dataclasses.replace(
        base, llm=ResilientLLM(models, **shared), judge=judge, retriever=retriever, gate=gate
    )


# A model gets one try, without retries, and has to start answering within ten seconds.
_TRIAL = LLMPolicy(
    first_token_timeout_s=10.0,
    stall_timeout_s=10.0,
    total_timeout_s=20.0,
    deadline_s=20.0,
    max_attempts=1,
)
_AGENT_TRIAL = [
    SystemMessage("This is a connection test. Reply with the word ok."),
    HumanMessage("ok?"),
]
# The judge's own prompt, on a reply its evidence supports.
_JUDGE_TRIAL = {
    "question": "Is there a free plan?",
    "answer": "Yes. The Free plan costs $0.",
    "evidence": ["Plans and pricing > Plan comparison\nFree: $0 per seat. Up to 5 seats."],
}


@tool
def connection_test() -> str:
    """Answer a connection test. Call it only if you are asked to."""
    return "ok"


def _turned_down(failure: Failure, label: str, model: str, role: str) -> str:
    """Why a test request to one model failed, in words for the visitor."""
    if failure.status == 401:
        return f"{label} did not accept this key."
    if failure.status == 402 or failure.reason == "quota":
        return f"Your {label} account has no credit for {model}."
    if failure.status == 403:
        return f"This key may not use {model} on {label}."
    if failure.status == 404:
        return f"{label} has no model called {model} for this key."
    if failure.reason == "rate_limited":
        return f"{label} is limiting this key right now. Try again in a minute."
    if failure.reason == "rejected":
        needs = "takes tool calls" if role == "agent" else "can answer in JSON"
        return (
            f"{label} turned down a test request to {model} ({failure.detail}). "
            f"The {role} needs a model that {needs}."
        )
    return f"{label} did not answer a test request to {model}. Try again."

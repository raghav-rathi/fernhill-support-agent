"""Stand-ins for the providers a visitor brings keys for, behind one httpx transport.

OpenRouter answers its key check, its public list of models, chat completions as a stream, and
reranking. OpenAI answers its list of models and chat completions. Deepgram answers its list of
projects. Every request is recorded with its Authorization header, so a test can say which key
went where.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx

OPENROUTER_KEY = "test-openrouter-key-of-a-visitor"
OPENAI_KEY = "test-openai-key-of-a-visitor"
DEEPGRAM_KEY = "test-deepgram-key-of-a-visitor"

CATALOG = [
    {
        "id": "google/gemma-4-31b-it",
        "pricing": {"prompt": "0.0000002", "completion": "0.0000004"},
        "supported_parameters": ["tools", "tool_choice", "response_format", "structured_outputs"],
    },
    {
        "id": "google/gemini-3.6-flash",
        "pricing": {"prompt": "0.00000075", "completion": "0.00000375"},
        "supported_parameters": ["tools", "tool_choice", "response_format", "structured_outputs"],
    },
    {
        "id": "openai/gpt-6-luna",
        "pricing": {"prompt": "0.0000001", "completion": "0.0000005"},
        "supported_parameters": ["tools", "tool_choice", "response_format", "structured_outputs"],
    },
    {
        "id": "acme/talker",  # a model that takes no tool calls
        "pricing": {"prompt": "0.000001", "completion": "0.000002"},
        "supported_parameters": ["response_format"],
    },
    {
        "id": "acme/free:free",
        "pricing": {"prompt": "0", "completion": "0"},
        "supported_parameters": ["tools", "tool_choice"],
    },
]


def _chunk(delta: dict, finish: str | None = None) -> bytes:
    body = {
        "id": "c1",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return f"data: {json.dumps(body)}\n\n".encode()


def _stream(delta: dict, finish: str) -> httpx.Response:
    usage = {
        "id": "c1",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [],
        "usage": {"prompt_tokens": 400, "completion_tokens": 30, "total_tokens": 430},
    }
    body = (
        _chunk({"role": "assistant", **delta})
        + _chunk({}, finish)
        + f"data: {json.dumps(usage)}\n\n".encode()
        + b"data: [DONE]\n\n"
    )
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)


@dataclass
class Seen:
    method: str
    host: str
    path: str
    auth: str | None
    body: dict | None


@dataclass
class FakeProviders:
    answer: str = "On a monthly plan you can ask for a refund within 14 days of the invoice [1]."
    credit: float | None = 4.5
    free_tier: bool = False  # OpenRouter serves only models whose names end in :free
    revoked: bool = False  # the key passed its check, and OpenRouter has refused it since
    chat_status: int | None = None  # every chat completion fails with this status
    seen: list[Seen] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport())

    def to(self, path: str) -> list[Seen]:
        return [s for s in self.seen if s.path.endswith(path)]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        auth = request.headers.get("authorization")
        url = request.url
        self.seen.append(Seen(request.method, url.host, url.path, auth, body))
        if url.host == "openrouter.ai":
            return self._openrouter(url.path, auth, body)
        if url.host == "api.openai.com":
            if auth != f"Bearer {OPENAI_KEY}":
                return httpx.Response(401, json={"error": {"message": "Incorrect API key"}})
            if url.path == "/v1/chat/completions":
                return self._chat(body)
            models = [{"id": "gpt-6-luna"}, {"id": "gpt-6.1-terra"}]
            return httpx.Response(200, json={"data": models})
        if url.path == "/v1/projects":  # Deepgram, wherever the settings put it
            if auth != f"Token {DEEPGRAM_KEY}":
                return httpx.Response(401, json={"err_msg": "Invalid credentials."})
            return httpx.Response(200, json={"projects": []})
        return httpx.Response(404)

    def _openrouter(self, path: str, auth: str | None, body: dict | None) -> httpx.Response:
        if path == "/api/v1/models":
            return httpx.Response(200, json={"data": CATALOG})
        if auth != f"Bearer {OPENROUTER_KEY}" or self.revoked:
            return httpx.Response(401, json={"error": {"message": "User not found.", "code": 401}})
        if path == "/api/v1/key":
            data = {"label": "test-ope...tor", "is_free_tier": self.free_tier}
            data["limit_remaining"] = self.credit
            return httpx.Response(200, json={"data": data})
        if path == "/api/v1/rerank":
            documents = body["documents"]
            results = [
                {"index": i, "relevance_score": 0.9 if i == 0 else 0.1}
                for i in range(len(documents))
            ]
            return httpx.Response(200, json={"results": results, "usage": {"cost": 0.0001}})
        if path == "/api/v1/chat/completions":
            if self.free_tier and not body["model"].endswith(":free"):
                return httpx.Response(402, json={"error": {"message": "Insufficient credits"}})
            return self._chat(body)
        return httpx.Response(404)

    def _chat(self, body: dict) -> httpx.Response:
        if self.chat_status is not None:
            return httpx.Response(self.chat_status, json={"error": {"message": "refused"}})
        system = str(body["messages"][0].get("content") or "")
        if "response_format" in body or system.startswith("You check a customer support"):
            verdict = {"grounded": True, "unsupported": [], "unresolved": False}
            return _stream({"content": json.dumps(verdict)}, "stop")
        if any(message.get("role") == "tool" for message in body["messages"]):
            return _stream({"content": self.answer}, "stop")
        if body.get("tools"):
            call = {
                "index": 0,
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "search_knowledge_base",
                    "arguments": json.dumps({"query": "refund window monthly plan"}),
                },
            }
            return _stream({"content": None, "tool_calls": [call]}, "tool_calls")
        return _stream({"content": self.answer}, "stop")

"""L1: a scriptable fake of the LiteLLM/vLLM gateway, in-process or as a local HTTP server.

Speaks enough of the real APIs for the Desk client, Forge (F2-F4, F10) and E1:

- ``GET  /v1/models``                 model list with vLLM's ``max_model_len``
- ``POST /v1/chat/completions``       OpenAI chat completions (``stream`` supported)
- ``POST /v1/messages``               Anthropic messages, minimal: text only (``stream`` supported)
- ``POST /v1/messages/count_tokens``  Anthropic token count
- ``POST /tokenize`` (and ``/v1/tokenize``)  vLLM tokenize; can be switched off to simulate its absence

Scripting: rules are matched in order against the requested model (alias), endpoint and prompt text
(substring or regex); each rule fires ``times`` times (None = forever). A rule's reply can be canned
content (text or JSON), a ``<think>`` span, malformed JSON, an HTTP error (429 with Retry-After, 5xx),
a delay (to make clients time out), a context-length error, a truncated reply (finish_reason=length),
or a different served model name. Requests above a model's ``max_model_len`` get vLLM's context error.
Every request is recorded for assertions. Nothing matched -> HTTP 400 ``fake_unscripted``.

Token counting is deterministic and documented: ASCII characters count 1 token per 4 (rounded up),
every other character (Persian, Arabic ...) 1 token each.

HTTP control endpoints for out-of-process users (Forge's TypeScript tests): ``POST /_fake/rules``
(append a list of rules), ``POST /_fake/reset`` (rules, models and log), ``PUT /_fake/models``,
``POST /_fake/default`` (fallback reply), ``GET /_fake/requests`` (the log).

Run it: ``python -m desk.llm.fake --port 8099 [--host 127.0.0.1] [--script rules.json]``; see
``desk/llm/README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import itertools
import json
import re
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Script shapes
# ---------------------------------------------------------------------------


class FakeModel(BaseModel):
    """A model the fake serves. ``id`` is what clients request (an alias such as ``fast``);
    ``served_model`` is what responses report (so families can be inferred)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    served_model: str | None = None
    max_model_len: int = 32768

    @property
    def served(self) -> str:
        return self.served_model or self.id


class FakeReply(BaseModel):
    """What to answer. ``content`` dicts and lists are sent as compact JSON (non-ASCII kept)."""

    model_config = ConfigDict(extra="forbid")

    content: str | dict[str, Any] | list[Any] | None = None
    think: str | None = Field(None, description="Prepended as <think>...</think> to the content.")
    reasoning_content: str | None = Field(None, description="Sent in message.reasoning_content.")
    status: int = 200
    error_message: str | None = None
    error_type: str | None = None
    retry_after_s: float | None = None
    context_length_error: bool = False
    delay_s: float = 0.0
    finish_reason: str = "stop"
    served_model: str | None = None
    usage: dict[str, int] | None = None

    def text(self) -> str:
        body = self.content
        if body is None:
            body = ""
        elif not isinstance(body, str):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        if self.think is not None:
            body = f"<think>{self.think}</think>{body}"
        return body


Endpoint = Literal["chat", "messages", "any"]


class FakeRule(BaseModel):
    """When a request matches every given condition, answer with ``reply``."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(None, description="Requested model id (alias); None matches any.")
    contains: str | None = Field(None, description="Substring of the prompt text (system + messages).")
    regex: str | None = Field(None, description="Regex searched in the prompt text.")
    header: dict[str, str] | None = Field(None, description="Request headers that must equal these values.")
    endpoint: Endpoint = "any"
    times: int | None = Field(1, description="How many requests this rule answers; None = unlimited.")
    reply: FakeReply

    def matches(self, endpoint: str, model: str, prompt: str, headers: Mapping[str, str]) -> bool:
        if self.endpoint != "any" and self.endpoint != endpoint:
            return False
        if self.model is not None and self.model != model:
            return False
        if self.contains is not None and self.contains not in prompt:
            return False
        if self.regex is not None and not re.search(self.regex, prompt, re.S):
            return False
        if self.header:
            for k, v in self.header.items():
                if headers.get(k.lower()) != v:
                    return False
        return True


class FakeScript(BaseModel):
    """A whole script, as loaded by ``--script file.json``."""

    model_config = ConfigDict(extra="forbid")

    models: list[FakeModel] | None = None
    rules: list[FakeRule] = Field(default_factory=list)
    default: FakeReply | None = None
    tokenize: bool = True


DEFAULT_MODELS: tuple[FakeModel, ...] = (
    FakeModel(id="fast", served_model="Qwen4-35B-A3B"),
    FakeModel(id="build", served_model="GLM-5.3-Flash", max_model_len=131072),
    FakeModel(id="deep", served_model="Kimi-K3.1-Pro", max_model_len=131072),
    FakeModel(id="check", served_model="Qwen3.8-27B"),
    FakeModel(id="vlm", served_model="Qwen3-VL"),
)


def fake_token_count(text: str) -> int:
    """Deterministic count: ceil(ASCII chars / 4) + one per non-ASCII character."""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return -(-ascii_n // 4) + (len(text) - ascii_n)


# ---------------------------------------------------------------------------
# Recorded requests and responses
# ---------------------------------------------------------------------------


@dataclass
class RecordedRequest:
    """One request as the fake saw it. ``authorization`` is masked."""

    seq: int
    endpoint: str
    method: str
    path: str
    model: str | None
    headers: dict[str, str]
    body: Any
    prompt_text: str
    prompt_tokens: int
    status: int = 0
    rule_index: int | None = None
    at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FakeResponse:
    status: int
    body: bytes
    headers: dict[str, str]
    delay_s: float = 0.0


def _content_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, str):
                out.append(part)
            elif isinstance(part, dict):
                if part.get("type") == "text":
                    out.append(str(part.get("text", "")))
                elif part.get("type") in ("image_url", "image", "input_image"):
                    out.append("[image]")
                elif part.get("type") == "tool_result":
                    out.append(_content_text(part.get("content")))
                elif part.get("type") == "tool_use":
                    out.append(json.dumps(part.get("input", {}), ensure_ascii=False))
        return "\n".join(out)
    return json.dumps(content, ensure_ascii=False)


def prompt_text_of(body: Mapping[str, Any]) -> str:
    """System + messages text of a chat or messages request, newline-joined, images as [image]."""
    parts = []
    if "system" in body:
        parts.append(_content_text(body.get("system")))
    for m in body.get("messages") or []:
        if isinstance(m, dict):
            parts.append(_content_text(m.get("content")))
    if "prompt" in body:
        parts.append(_content_text(body.get("prompt")))
    return "\n".join(p for p in parts if p)


def _json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------------------
# The fake
# ---------------------------------------------------------------------------


class FakeGateway:
    """Thread-safe scripted gateway. Use ``transport()`` for in-process httpx clients or ``serve()``
    for a real local HTTP server."""

    def __init__(
        self,
        models: Sequence[FakeModel] | None = None,
        *,
        default: FakeReply | None = None,
        tokenize: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._models: dict[str, FakeModel] = {}
        self.set_models(models if models is not None else DEFAULT_MODELS)
        self._rules: list[FakeRule] = []
        self._used: list[int] = []
        self.default = default
        self.tokenize_enabled = tokenize
        self.requests: list[RecordedRequest] = []
        self._seq = itertools.count(1)
        self._ids = itertools.count(1)

    # -- scripting ------------------------------------------------------------------------------

    @classmethod
    def from_script(cls, script: FakeScript | Mapping[str, Any]) -> FakeGateway:
        s = script if isinstance(script, FakeScript) else FakeScript.model_validate(script)
        gw = cls(s.models, default=s.default, tokenize=s.tokenize)
        for r in s.rules:
            gw.add(r)
        return gw

    def set_models(self, models: Sequence[FakeModel]) -> None:
        with self._lock:
            self._models = {m.id: m for m in models}

    def add(self, rule: FakeRule | Mapping[str, Any]) -> FakeRule:
        r = rule if isinstance(rule, FakeRule) else FakeRule.model_validate(rule)
        with self._lock:
            self._rules.append(r)
            self._used.append(0)
        return r

    def reply(
        self,
        model: str | None = None,
        content: str | dict[str, Any] | list[Any] | None = None,
        *,
        contains: str | None = None,
        regex: str | None = None,
        endpoint: Endpoint = "any",
        times: int | None = 1,
        **reply_fields: Any,
    ) -> FakeRule:
        """Shortcut: ``gw.reply("fast", {"total": "12"})``, ``gw.reply("fast", status=429, times=2)``."""
        return self.add(
            FakeRule(
                model=model,
                contains=contains,
                regex=regex,
                endpoint=endpoint,
                times=times,
                reply=FakeReply(content=content, **reply_fields),
            )
        )

    def reset(self) -> None:
        with self._lock:
            self._rules.clear()
            self._used.clear()
            self.requests.clear()
            self.default = None
            self._models = {m.id: m for m in DEFAULT_MODELS}
            self.tokenize_enabled = True

    def pending(self) -> list[FakeRule]:
        """Rules with uses left (tests assert this is empty when every scripted reply was consumed)."""
        with self._lock:
            return [
                r for r, u in zip(self._rules, self._used, strict=True) if r.times is not None and u < r.times
            ]

    def requests_to(self, endpoint: str | None = None, model: str | None = None) -> list[RecordedRequest]:
        with self._lock:
            return [
                r
                for r in self.requests
                if (endpoint is None or r.endpoint == endpoint) and (model is None or r.model == model)
            ]

    # -- core handler ---------------------------------------------------------------------------

    def handle(self, method: str, path: str, headers: Mapping[str, str], body: bytes) -> FakeResponse:
        """Answer one request. Pure apart from the log and rule counters; delays are returned, not slept."""
        hdrs = {k.lower(): v for k, v in headers.items()}
        path = path.split("?", 1)[0].rstrip("/") or "/"
        try:
            data = json.loads(body.decode("utf-8")) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._error("chat", 400, "request body is not valid UTF-8 JSON", "invalid_request_error")

        if path.startswith("/_fake"):
            return self._control(method, path, data)
        if method == "GET" and path in ("/v1/models", "/models"):
            return self._models_list()
        if method == "POST" and path in ("/tokenize", "/v1/tokenize"):
            return self._tokenize(data, hdrs)
        if method == "POST" and path in ("/v1/messages/count_tokens", "/messages/count_tokens"):
            return self._count_tokens(data, hdrs)
        if method == "POST" and path in ("/v1/chat/completions", "/chat/completions"):
            return self._generate("chat", method, path, hdrs, data)
        if method == "POST" and path in ("/v1/messages", "/messages"):
            return self._generate("messages", method, path, hdrs, data)
        return self._error("chat", 404, f"no route {method} {path}", "not_found")

    def _log(self, endpoint: str, method: str, path: str, hdrs: dict[str, str], data: Any) -> RecordedRequest:
        masked = {k: ("***" if k in ("authorization", "x-api-key") else v) for k, v in hdrs.items()}
        prompt = prompt_text_of(data) if isinstance(data, dict) else ""
        rec = RecordedRequest(
            seq=next(self._seq),
            endpoint=endpoint,
            method=method,
            path=path,
            model=data.get("model") if isinstance(data, dict) else None,
            headers=masked,
            body=data,
            prompt_text=prompt,
            prompt_tokens=fake_token_count(prompt),
        )
        with self._lock:
            self.requests.append(rec)
        return rec

    def _error(
        self,
        endpoint: str,
        status: int,
        message: str,
        etype: str,
        *,
        code: str | None = None,
        retry_after: float | None = None,
        delay_s: float = 0.0,
    ) -> FakeResponse:
        if endpoint == "messages":
            body = {"type": "error", "error": {"type": etype, "message": message}}
        else:
            body = {"error": {"message": message, "type": etype, "code": code or status}}
        headers = {"content-type": "application/json; charset=utf-8"}
        if retry_after is not None:
            headers["retry-after"] = f"{retry_after:g}"
        return FakeResponse(status, _json_bytes(body), headers, delay_s)

    def _control(self, method: str, path: str, data: Any) -> FakeResponse:
        ok = FakeResponse(200, b'{"ok":true}', {"content-type": "application/json"})
        if method == "GET" and path == "/_fake/requests":
            with self._lock:
                items = [r.to_dict() for r in self.requests]
            return FakeResponse(200, _json_bytes({"requests": items}), {"content-type": "application/json"})
        if method == "POST" and path == "/_fake/reset":
            self.reset()
            return ok
        if method == "POST" and path == "/_fake/rules":
            for r in data if isinstance(data, list) else data.get("rules", []):
                self.add(r)
            return ok
        if method == "PUT" and path == "/_fake/models":
            self.set_models(
                [FakeModel.model_validate(m) for m in (data if isinstance(data, list) else data["models"])]
            )
            return ok
        if method == "POST" and path == "/_fake/default":
            self.default = FakeReply.model_validate(data) if data else None
            return ok
        if method == "POST" and path == "/_fake/tokenize":
            self.tokenize_enabled = bool(data.get("enabled", True))
            return ok
        return self._error("chat", 404, f"no control route {method} {path}", "not_found")

    def _models_list(self) -> FakeResponse:
        with self._lock:
            data = [
                {
                    "id": m.id,
                    "object": "model",
                    "owned_by": "fake",
                    "root": m.served,
                    "max_model_len": m.max_model_len,
                }
                for m in self._models.values()
            ]
        return FakeResponse(
            200, _json_bytes({"object": "list", "data": data}), {"content-type": "application/json"}
        )

    def _tokenize(self, data: Any, hdrs: dict[str, str]) -> FakeResponse:
        if not self.tokenize_enabled:
            return FakeResponse(404, b'{"detail":"Not Found"}', {"content-type": "application/json"})
        self._log("tokenize", "POST", "/tokenize", hdrs, data)
        model = self._models.get(str(data.get("model")))
        n = fake_token_count(prompt_text_of(data))
        body = {"count": n, "max_model_len": model.max_model_len if model else None, "tokens": list(range(n))}
        return FakeResponse(200, _json_bytes(body), {"content-type": "application/json"})

    def _count_tokens(self, data: Any, hdrs: dict[str, str]) -> FakeResponse:
        self._log("count_tokens", "POST", "/v1/messages/count_tokens", hdrs, data)
        n = fake_token_count(prompt_text_of(data))
        return FakeResponse(200, _json_bytes({"input_tokens": n}), {"content-type": "application/json"})

    def _pick(
        self, endpoint: str, model: str, prompt: str, hdrs: dict[str, str]
    ) -> tuple[int | None, FakeReply | None]:
        with self._lock:
            for i, r in enumerate(self._rules):
                if r.times is not None and self._used[i] >= r.times:
                    continue
                if r.matches(endpoint, model, prompt, hdrs):
                    self._used[i] += 1
                    return i, r.reply
        return None, self.default

    def _generate(
        self, endpoint: str, method: str, path: str, hdrs: dict[str, str], data: Any
    ) -> FakeResponse:
        if not isinstance(data, dict):
            return self._error(endpoint, 400, "request body must be a JSON object", "invalid_request_error")
        rec = self._log(endpoint, method, path, hdrs, data)
        model_id = str(data.get("model") or "")
        model = self._models.get(model_id)
        if model is None:
            rec.status = 404
            return self._error(
                endpoint,
                404,
                f"The model `{model_id}` does not exist.",
                "not_found_error",
                code="model_not_found",
            )

        max_out = int(data.get("max_tokens") or data.get("max_completion_tokens") or 0)
        too_long = rec.prompt_tokens + max_out > model.max_model_len
        # An over-long request never consumes a scripted rule (the real server rejects it before decoding).
        rule_index, reply = (
            (None, None) if too_long else self._pick(endpoint, model_id, rec.prompt_text, hdrs)
        )
        rec.rule_index = rule_index
        if too_long or (reply is not None and reply.context_length_error):
            rec.status = 400
            asked = rec.prompt_tokens + max_out
            msg = (
                f"This model's maximum context length is {model.max_model_len} tokens. However, you "
                f"requested {asked} tokens ({rec.prompt_tokens} in the messages, {max_out} in the "
                "completion). Please reduce the length of the messages or completion."
            )
            etype = "invalid_request_error" if endpoint == "messages" else "BadRequestError"
            return self._error(
                endpoint,
                400,
                msg,
                etype,
                code="context_length_exceeded",
                delay_s=reply.delay_s if reply else 0,
            )
        if reply is None:
            rec.status = 400
            return self._error(
                endpoint,
                400,
                f"fake gateway: no scripted reply for model {model_id!r} on {endpoint}",
                "fake_unscripted",
            )
        if reply.status != 200:
            rec.status = reply.status
            default_type = {429: "rate_limit_error", 529: "overloaded_error"}.get(reply.status, "api_error")
            return self._error(
                endpoint,
                reply.status,
                reply.error_message or f"scripted HTTP {reply.status}",
                reply.error_type or default_type,
                retry_after=reply.retry_after_s,
                delay_s=reply.delay_s,
            )
        rec.status = 200
        text = reply.text()
        served = reply.served_model or model.served
        tin = (reply.usage or {}).get("prompt_tokens", rec.prompt_tokens)
        tout = (reply.usage or {}).get("completion_tokens", fake_token_count(text))
        stream = bool(data.get("stream"))
        if endpoint == "chat":
            return self._chat_response(text, served, reply, tin, tout, stream, data)
        return self._messages_response(text, served, reply, tin, tout, stream)

    def _chat_response(
        self,
        text: str,
        served: str,
        reply: FakeReply,
        tin: int,
        tout: int,
        stream: bool,
        data: dict[str, Any],
    ) -> FakeResponse:
        cid = f"chatcmpl-fake-{next(self._ids)}"
        created = int(time.time())
        usage = {"prompt_tokens": tin, "completion_tokens": tout, "total_tokens": tin + tout}
        if not stream:
            message: dict[str, Any] = {"role": "assistant", "content": text}
            if reply.reasoning_content is not None:
                message["reasoning_content"] = reply.reasoning_content
            body = {
                "id": cid,
                "object": "chat.completion",
                "created": created,
                "model": served,
                "choices": [{"index": 0, "message": message, "finish_reason": reply.finish_reason}],
                "usage": usage,
            }
            return FakeResponse(
                200, _json_bytes(body), {"content-type": "application/json; charset=utf-8"}, reply.delay_s
            )

        def chunk(delta: dict[str, Any], finish: str | None) -> dict[str, Any]:
            return {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": served,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }

        events = [
            chunk({"role": "assistant", "content": ""}, None),
            chunk({"content": text}, None),
            chunk({}, reply.finish_reason),
        ]
        if (data.get("stream_options") or {}).get("include_usage"):
            events.append(
                {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": served,
                    "choices": [],
                    "usage": usage,
                }
            )
        payload = b"".join(b"data: " + _json_bytes(e) + b"\n\n" for e in events) + b"data: [DONE]\n\n"
        return FakeResponse(200, payload, {"content-type": "text/event-stream; charset=utf-8"}, reply.delay_s)

    def _messages_response(
        self, text: str, served: str, reply: FakeReply, tin: int, tout: int, stream: bool
    ) -> FakeResponse:
        mid = f"msg_fake_{next(self._ids)}"
        stop = {"length": "max_tokens", "stop": "end_turn"}.get(reply.finish_reason, reply.finish_reason)
        content = [{"type": "text", "text": text}]
        if not stream:
            body = {
                "id": mid,
                "type": "message",
                "role": "assistant",
                "model": served,
                "content": content,
                "stop_reason": stop,
                "stop_sequence": None,
                "usage": {"input_tokens": tin, "output_tokens": tout},
            }
            return FakeResponse(
                200, _json_bytes(body), {"content-type": "application/json; charset=utf-8"}, reply.delay_s
            )
        events: list[tuple[str, dict[str, Any]]] = [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": mid,
                        "type": "message",
                        "role": "assistant",
                        "model": served,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": tin, "output_tokens": 0},
                    },
                },
            ),
            (
                "content_block_start",
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": stop, "stop_sequence": None},
                    "usage": {"output_tokens": tout},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
        payload = b"".join(
            f"event: {name}\n".encode() + b"data: " + _json_bytes(ev) + b"\n\n" for name, ev in events
        )
        return FakeResponse(200, payload, {"content-type": "text/event-stream; charset=utf-8"}, reply.delay_s)

    # -- in-process transport ---------------------------------------------------------------------

    def transport(self) -> Any:
        """An ``httpx.MockTransport`` serving this fake (async clients get real ``asyncio.sleep`` delays,
        so client timeouts fire; sync clients block for the delay)."""
        import httpx

        def to_httpx(resp: FakeResponse) -> httpx.Response:
            return httpx.Response(resp.status, content=resp.body, headers=resp.headers)

        gw = self

        class _Transport(httpx.BaseTransport, httpx.AsyncBaseTransport):
            def handle_request(self, request: httpx.Request) -> httpx.Response:
                resp = gw.handle(
                    request.method, request.url.raw_path.decode(), dict(request.headers), request.read()
                )
                if resp.delay_s:
                    time.sleep(resp.delay_s)
                return to_httpx(resp)

            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                body = await request.aread()
                resp = gw.handle(request.method, request.url.raw_path.decode(), dict(request.headers), body)
                if resp.delay_s:
                    await asyncio.sleep(resp.delay_s)
                return to_httpx(resp)

        return _Transport()

    # -- HTTP server ------------------------------------------------------------------------------

    @contextlib.contextmanager
    def serve(self, host: str = "127.0.0.1", port: int = 0) -> Iterator[FakeServer]:
        """Run a real HTTP server on a thread for the duration of the ``with`` block."""
        server = FakeServer(self, host, port)
        server.start()
        try:
            yield server
        finally:
            server.stop()


class FakeServer:
    """A ThreadingHTTPServer bound to the fake. ``base_url`` ends in ``/v1`` (OpenAI style);
    ``root_url`` is for Anthropic clients and ``/tokenize``."""

    def __init__(self, gateway: FakeGateway, host: str = "127.0.0.1", port: int = 0) -> None:
        self.gateway = gateway
        self._stop = threading.Event()
        stop = self._stop

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _serve(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                resp = gateway.handle(self.command, self.path, dict(self.headers.items()), body)
                if resp.delay_s and stop.wait(resp.delay_s):
                    return
                try:
                    self.send_response(resp.status)
                    for k, v in resp.headers.items():
                        self.send_header(k, v)
                    self.send_header("content-length", str(len(resp.body)))
                    self.end_headers()
                    self.wfile.write(resp.body)
                except (BrokenPipeError, ConnectionResetError):
                    return

            do_GET = do_POST = do_PUT = do_DELETE = _serve

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            block_on_close = False
            allow_reuse_address = True

        self._httpd = Server((host, port), Handler)
        self.host, self.port = self._httpd.server_address[:2]
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="fake-gateway", daemon=True)

    @property
    def root_url(self) -> str:
        host = f"[{self.host}]" if ":" in str(self.host) else self.host
        return f"http://{host}:{self.port}"

    @property
    def base_url(self) -> str:
        return f"{self.root_url}/v1"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)

    def serve_forever(self) -> None:
        self._httpd.serve_forever()


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m desk.llm.fake", description="Scriptable fake model gateway (tests only)."
    )
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=8099, help="port (0 = any free port; default 8099)")
    ap.add_argument("--script", type=Path, help="JSON file: {models, rules, default, tokenize} (FakeScript)")
    ap.add_argument("--no-tokenize", action="store_true", help="answer /tokenize with 404")
    args = ap.parse_args(argv)

    if args.script:
        gw = FakeGateway.from_script(json.loads(args.script.read_text(encoding="utf-8")))
    else:
        gw = FakeGateway()
    if args.no_tokenize:
        gw.tokenize_enabled = False
    server = FakeServer(gw, args.host, args.port)
    print(f"fake gateway on {server.base_url} (Anthropic root {server.root_url}); Ctrl-C to stop", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server._httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""L1: async OpenAI-compatible client for the on-prem LiteLLM gateway, and a sync facade.

What it does per call: POST ``/chat/completions`` with ``response_format`` JSON Schema (strict),
temperature 0 and no tools; retries 429 / 5xx / timeouts / connection errors with backoff (honouring
``Retry-After``); sends an ``x-forge-session`` affinity header plus desk, step and item tags; records
alias, served model, family, latency and tokens for every HTTP attempt; refuses any base URL that is
not loopback, private, or explicitly allow-listed. It never talks to a cloud API.

The step runner (retry with the validation error, escalation, "needs a person") lives in
``desk.llm.steps``; ``GatewayClient.run_step`` delegates to it.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import os
import random
import re
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar
from urllib.parse import quote, urlsplit

from desk.interfaces import DeskError, ModelOutputInvalid, NeedsPerson, StepResult, StepSpec, UrlNotAllowed
from desk.types import ModelAlias, ModelInfo, Reason, ReasonCode

T = TypeVar("T")

# ---------------------------------------------------------------------------
# Reason codes
# ---------------------------------------------------------------------------

# Precise L1 codes travel in Reason.params["l1_code"]. Until the additive reason codes proposed in
# office/contracts/CHANGES.md are accepted, each maps to the closest existing ReasonCode here (the only
# place to change once they are).
L1Code = Literal[
    "url_not_allowed",
    "model_output_invalid",
    "model_unavailable",
    "model_context_exceeded",
    "model_auth_failed",
    "model_error",
    "ladder_exhausted",
    "checker_same_family",
]

_INTERIM_CODE: dict[str, ReasonCode] = {
    "url_not_allowed": ReasonCode.op_not_allowed,
    "model_output_invalid": ReasonCode.unparseable_value,
    "model_unavailable": ReasonCode.insufficient_evidence,
    "model_context_exceeded": ReasonCode.insufficient_evidence,
    "model_auth_failed": ReasonCode.op_not_allowed,
    "model_error": ReasonCode.insufficient_evidence,
    "ladder_exhausted": ReasonCode.insufficient_evidence,
    "checker_same_family": ReasonCode.op_not_allowed,
}


def l1_reason(l1_code: L1Code, message: str, **params: str | int | float | bool | None) -> Reason:
    """A contract Reason for an L1 condition; the exact L1 code is in params['l1_code']."""
    clean = {k: v for k, v in params.items() if v is not None}
    return Reason(code=_INTERIM_CODE[l1_code], message=message[:2000], params={"l1_code": l1_code, **clean})


# ---------------------------------------------------------------------------
# Errors (DeskError subclasses: typed, never parsed by message)
# ---------------------------------------------------------------------------


class GatewayError(DeskError):
    """A call to the gateway failed. ``status`` is the HTTP status, or None for transport failures."""

    def __init__(self, reason: Reason, status: int | None = None) -> None:
        super().__init__(reason)
        self.status = status


class GatewayUnavailable(GatewayError):
    """Retryable failures (429, 5xx, timeout, connection) persisted after every retry."""


class ContextTooLong(GatewayError):
    """The request does not fit the model's context window (pre-flight count or server error)."""


class GatewayAuthError(GatewayError):
    """401/403 from the gateway: a configuration problem, raised loudly rather than escalated."""


class CheckerFamilyRefused(DeskError):
    """A check step would run on the maker's model family (or an unknown family)."""


# ---------------------------------------------------------------------------
# Base URL allowlist (on-prem only)
# ---------------------------------------------------------------------------


def _host_allowed(host: str, allowed_hosts: Sequence[str]) -> bool:
    host = host.lower().rstrip(".")
    for entry in allowed_hosts:
        e = entry.lower().rstrip(".")
        if not e:
            continue
        if e.startswith("."):
            if host.endswith(e) and host != e.lstrip("."):
                return True
        elif host == e:
            return True
    return False


def check_base_url(url: str, allowed_hosts: Sequence[str] = ()) -> str:
    """Return the normalised base URL, or raise UrlNotAllowed.

    Allowed: http/https, no credentials in the URL, host is ``localhost``, a loopback or private IP
    literal (RFC 1918, RFC 4193 ULA), or a host named in ``allowed_hosts`` (exact, or ``.suffix``).
    Link-local (cloud metadata), unspecified, multicast, reserved and public addresses are refused even
    if allow-listed as literals; unknown host names are refused unless allow-listed.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UrlNotAllowed(l1_reason("url_not_allowed", f"scheme not allowed: {parts.scheme!r}"))
    if parts.username or parts.password:
        raise UrlNotAllowed(l1_reason("url_not_allowed", "credentials in the base URL are not allowed"))
    host = parts.hostname
    if not host:
        raise UrlNotAllowed(l1_reason("url_not_allowed", "base URL has no host"))
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        bad = ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved
        if not ip.is_loopback and (bad or not ip.is_private):
            raise UrlNotAllowed(l1_reason("url_not_allowed", f"address not allowed: {host}", host=host))
    elif host.lower() != "localhost" and not _host_allowed(host, allowed_hosts):
        raise UrlNotAllowed(
            l1_reason(
                "url_not_allowed",
                f"host {host!r} is not in the internal allowlist (DESK_LLM_ALLOWED_HOSTS)",
                host=host,
            )
        )
    return url.rstrip("/")


# ---------------------------------------------------------------------------
# Families
# ---------------------------------------------------------------------------

_FAMILY_PATTERNS: tuple[tuple[str, str], ...] = (
    ("qwen", "qwen"),
    ("qwq", "qwen"),
    ("chatglm", "glm"),
    ("glm", "glm"),
    ("deepseek", "deepseek"),
    ("kimi", "kimi"),
    ("moonshot", "kimi"),
    ("gemma", "gemma"),
    ("llama", "llama"),
    ("mixtral", "mistral"),
    ("mistral", "mistral"),
    ("paddleocr", "paddle"),
    ("phi", "phi"),
)


def infer_family(model_id: str) -> str | None:
    """Family from a served model id (``hosted_vllm/Qwen4-35B-A3B`` -> ``qwen``); None if unknown."""
    low = model_id.lower()
    for needle, family in _FAMILY_PATTERNS:
        if re.search(rf"(^|[/_\-.:\s]){re.escape(needle)}", low):
            return family
    return None


# ---------------------------------------------------------------------------
# Token estimate
# ---------------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    """Rough, deliberately generous token estimate used only when the server has no /tokenize.

    ASCII runs at ~4 characters per token; Persian/Arabic and other non-ASCII at ~1 character per token
    (open tokenizers spend far more tokens on Arabic script than characters/4 suggests).
    """
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return -(-ascii_n // 4) + (len(text) - ascii_n)


# ---------------------------------------------------------------------------
# Output parsing
# ---------------------------------------------------------------------------

_THINK_SPAN = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"^```(?:json)?[ \t]*\n?(.*?)\n?```$", re.S | re.I)


class OutputParseError(ValueError):
    """Model content is not one clean JSON value."""


def strip_reasoning(content: str) -> str:
    """Remove ``<think>`` spans (complete ones, and a leading span whose opening tag was in the prompt
    template, as Qwen3-style templates do) and one surrounding Markdown code fence. Nothing else."""
    text = _THINK_SPAN.sub("", content)
    low = text.lower()
    if "</think>" in low:
        text = text[low.rindex("</think>") + len("</think>") :]
    if "<think>" in text.lower():
        raise OutputParseError("unterminated <think> span: the reply contains reasoning but no answer")
    text = text.strip()
    m = _FENCE.match(text)
    if m:
        text = m.group(1).strip()
    return text


def _reject_constant(name: str) -> Any:
    raise OutputParseError(f"non-standard JSON constant {name}")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise OutputParseError(f"duplicate key {k!r}")
        out[k] = v
    return out


def parse_json_content(content: str) -> Any:
    """Parse model content as exactly one JSON value. No substring hunting, no repair, no guessing."""
    text = strip_reasoning(content)
    if not text:
        raise OutputParseError("empty reply")
    try:
        return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicates)
    except json.JSONDecodeError as e:
        raise OutputParseError(f"invalid JSON: {e.msg} at line {e.lineno} column {e.colno}") from None


def validate_output(value: Any, schema: Mapping[str, Any]) -> list[str]:
    """JSON Schema (2020-12) errors as short strings; empty when valid."""
    import jsonschema

    cls = jsonschema.validators.validator_for(schema, default=jsonschema.Draft202012Validator)
    validator = cls(schema, format_checker=cls.FORMAT_CHECKER)
    errors = sorted(validator.iter_errors(value), key=lambda e: list(e.absolute_path))
    out = []
    for err in errors[:8]:
        path = "/".join(str(p) for p in err.absolute_path) or "(root)"
        out.append(f"{path}: {err.message[:300]}")
    return out


# ---------------------------------------------------------------------------
# Configuration and records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GatewayConfig:
    """Connection settings. ``alias_models`` maps a contract alias to the gateway's model name (default:
    the alias itself, e.g. ``fast``; a deployment may use ``desk-extract``). ``alias_families`` declares
    each alias's family up front so the checker rule can be enforced at start-up; the family actually
    recorded per call comes from the served model id when recognisable, else from this map."""

    base_url: str
    api_key: str | None = None
    allowed_hosts: tuple[str, ...] = ()
    alias_models: Mapping[str, str] = field(default_factory=dict)
    alias_families: Mapping[str, str] = field(default_factory=dict)
    model_families: Mapping[str, str] = field(default_factory=dict)
    timeout_s: float = 120.0
    connect_timeout_s: float = 5.0
    max_retries: int = 3
    backoff_base_s: float = 0.5
    backoff_max_s: float = 20.0
    max_tokens: int = 4096
    send_metadata: bool = True
    use_tokenize: bool = True
    preflight_ratio: float = 0.8
    record_limit: int = 10_000

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, **overrides: Any) -> GatewayConfig:
        """``DESK_LLM_BASE_URL`` (required), ``DESK_LLM_API_KEY``, ``DESK_LLM_ALLOWED_HOSTS`` (comma
        list), ``DESK_LLM_TIMEOUT_S``, ``DESK_LLM_ALIAS_MODELS`` and ``DESK_LLM_ALIAS_FAMILIES``
        (``alias=value`` comma lists)."""
        e = os.environ if env is None else env

        def pairs(raw: str) -> dict[str, str]:
            out = {}
            for item in raw.split(","):
                if "=" in item:
                    k, v = item.split("=", 1)
                    out[k.strip()] = v.strip()
            return out

        kw: dict[str, Any] = {"base_url": e["DESK_LLM_BASE_URL"]}
        if e.get("DESK_LLM_API_KEY"):
            kw["api_key"] = e["DESK_LLM_API_KEY"]
        if e.get("DESK_LLM_ALLOWED_HOSTS"):
            kw["allowed_hosts"] = tuple(
                h.strip() for h in e["DESK_LLM_ALLOWED_HOSTS"].split(",") if h.strip()
            )
        if e.get("DESK_LLM_TIMEOUT_S"):
            kw["timeout_s"] = float(e["DESK_LLM_TIMEOUT_S"])
        if e.get("DESK_LLM_ALIAS_MODELS"):
            kw["alias_models"] = pairs(e["DESK_LLM_ALIAS_MODELS"])
        if e.get("DESK_LLM_ALIAS_FAMILIES"):
            kw["alias_families"] = pairs(e["DESK_LLM_ALIAS_FAMILIES"])
        kw.update(overrides)
        return cls(**kw)

    def model_name(self, alias: ModelAlias | str) -> str:
        key = str(alias)
        return self.alias_models.get(key, key)

    def declared_family(self, alias: ModelAlias | str) -> str | None:
        return self.alias_families.get(str(alias))


@dataclass(frozen=True)
class CallRecord:
    """One HTTP attempt against the gateway (also failed ones)."""

    alias: str
    requested_model: str
    served_model: str | None
    family: str | None
    latency_s: float
    tokens_in: int
    tokens_out: int
    status: int | None
    outcome: Literal["ok", "retryable_error", "error", "timeout", "connection_error", "context_too_long"]
    transport_attempt: int
    desk_id: str | None
    step: str | None
    item: str | None
    session: str
    error: str | None = None


@dataclass(frozen=True)
class Completion:
    """A successful chat completion (content not yet validated)."""

    content: str
    model: ModelInfo
    tokens_in: int
    tokens_out: int
    latency_s: float
    finish_reason: str | None


# ---------------------------------------------------------------------------
# The async client
# ---------------------------------------------------------------------------

_RETRYABLE = {408, 409, 425, 429, 500, 502, 503, 504}
_CONTEXT_MSG = re.compile(
    r"maximum context length|context length|context_length_exceeded|too many tokens", re.I
)


def _sniff_image(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    return "application/octet-stream"


def user_content(text: str, images: Sequence[bytes] | None) -> str | list[dict[str, Any]]:
    if not images:
        return text
    parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
    for img in images:
        b64 = base64.b64encode(img).decode("ascii")
        parts.append({"type": "image_url", "image_url": {"url": f"data:{_sniff_image(img)};base64,{b64}"}})
    return parts


def _error_text(body: Any, raw: str) -> tuple[str, str | None]:
    """(message, code) from OpenAI/LiteLLM ``{"error": {...}}`` or vLLM ``{"message": ...}`` bodies."""
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or raw)[:1000], (str(err["code"]) if err.get("code") else None)
        if isinstance(err, str):
            return err[:1000], None
        if "message" in body:
            return str(body["message"])[:1000], (str(body["code"]) if body.get("code") else None)
    return raw[:1000], None


class GatewayClient:
    """Async client. Use ``async with GatewayClient(cfg) as c`` or call ``aclose()``.

    ``transport`` lets tests inject the in-process fake (``FakeGateway().transport()``)."""

    def __init__(
        self,
        config: GatewayConfig,
        *,
        transport: Any = None,
        on_call: Callable[[CallRecord], None] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        import httpx

        self.config = config
        self.base_url = check_base_url(config.base_url, config.allowed_hosts)
        self.root_url = self.base_url[: -len("/v1")] if self.base_url.endswith("/v1") else self.base_url
        headers = {"user-agent": "forge-desk-l1/0.1", "accept": "application/json"}
        if config.api_key:
            headers["authorization"] = f"Bearer {config.api_key}"
        timeout = httpx.Timeout(config.timeout_s, connect=config.connect_timeout_s)
        self._http = httpx.AsyncClient(
            timeout=timeout, headers=headers, transport=transport, follow_redirects=False, trust_env=False
        )
        self._on_call = on_call
        self._sleep = sleep
        self.records: deque[CallRecord] = deque(maxlen=config.record_limit)
        self._windows: dict[str, int] | None = None
        self._tokenize_supported: bool | None = None if config.use_tokenize else False

    async def __aenter__(self) -> GatewayClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- low-level HTTP with retries ---------------------------------------------------------------

    def _record(self, rec: CallRecord) -> None:
        self.records.append(rec)
        if self._on_call is not None:
            self._on_call(rec)

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        cfg = self.config
        if retry_after:
            with contextlib.suppress(ValueError):
                return min(max(float(retry_after), 0.0), cfg.backoff_max_s)
        base = cfg.backoff_base_s * (2**attempt)
        return min(base * (0.5 + random.random() / 2), cfg.backoff_max_s)

    async def _post_json(
        self,
        url: str,
        payload: Mapping[str, Any],
        headers: Mapping[str, str],
        *,
        alias: str,
        requested_model: str,
        tags: tuple[str | None, str | None, str | None],
        session: str,
    ) -> tuple[dict[str, Any], float, int]:
        """POST with retries; returns (body, latency of the successful attempt, transport attempt no)."""
        import httpx

        cfg = self.config
        desk_id, step, item = tags
        last_reason: Reason | None = None
        last_status: int | None = None
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs = {"content-type": "application/json; charset=utf-8", **headers}
        for attempt in range(cfg.max_retries + 1):
            t0 = time.perf_counter()
            retry_after: str | None = None

            def rec(
                outcome: Any,
                status: int | None,
                error: str | None,
                *,
                _t0: float = t0,
                _attempt: int = attempt,
            ) -> None:
                self._record(
                    CallRecord(
                        alias=alias,
                        requested_model=requested_model,
                        served_model=None,
                        family=None,
                        latency_s=time.perf_counter() - _t0,
                        tokens_in=0,
                        tokens_out=0,
                        status=status,
                        outcome=outcome,
                        transport_attempt=_attempt + 1,
                        desk_id=desk_id,
                        step=step,
                        item=item,
                        session=session,
                        error=error,
                    )
                )

            try:
                async with asyncio.timeout(cfg.timeout_s):
                    resp = await self._http.post(url, content=body_bytes, headers=hdrs)
                    raw = resp.text
            except (TimeoutError, httpx.TimeoutException):
                rec("timeout", None, f"timed out after {cfg.timeout_s}s")
                last_reason = l1_reason("model_unavailable", f"{requested_model}: timed out", alias=alias)
                last_status = None
            except httpx.TransportError as e:
                rec("connection_error", None, type(e).__name__)
                last_reason = l1_reason(
                    "model_unavailable", f"{requested_model}: {type(e).__name__}", alias=alias
                )
                last_status = None
            else:
                latency = time.perf_counter() - t0
                try:
                    body = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    body = None
                if resp.status_code == 200 and isinstance(body, dict):
                    return body, latency, attempt + 1
                msg, code = _error_text(body, raw)
                status = resp.status_code
                if status == 200:
                    rec("retryable_error", status, "response is not a JSON object")
                    last_reason = l1_reason("model_error", "gateway returned a non-JSON body", alias=alias)
                    last_status = status
                elif status == 400 and (code == "context_length_exceeded" or _CONTEXT_MSG.search(msg)):
                    rec("context_too_long", status, msg)
                    raise ContextTooLong(
                        l1_reason("model_context_exceeded", msg, alias=alias, model=requested_model), status
                    )
                elif status in (401, 403):
                    rec("error", status, msg)
                    raise GatewayAuthError(l1_reason("model_auth_failed", msg, alias=alias), status)
                elif status in _RETRYABLE:
                    rec("retryable_error", status, msg)
                    retry_after = resp.headers.get("retry-after")
                    last_reason = l1_reason(
                        "model_unavailable",
                        f"{requested_model}: HTTP {status}: {msg}",
                        alias=alias,
                        status=status,
                    )
                    last_status = status
                else:
                    rec("error", status, msg)
                    raise GatewayError(
                        l1_reason(
                            "model_error",
                            f"{requested_model}: HTTP {status}: {msg}",
                            alias=alias,
                            status=status,
                        ),
                        status,
                    )
            if attempt < cfg.max_retries:
                await self._sleep(self._backoff(attempt, retry_after))
        assert last_reason is not None
        raise GatewayUnavailable(last_reason, last_status)

    # -- models, windows, tokenize -------------------------------------------------------------------

    async def list_models(self, refresh: bool = False) -> dict[str, int | None]:
        """Model ids served by the gateway and their ``max_model_len`` (None when not reported)."""
        if self._windows is not None and not refresh:
            return dict(self._windows)  # type: ignore[arg-type]
        resp = await self._http.get(f"{self.base_url}/models")
        resp.raise_for_status()
        out: dict[str, int | None] = {}
        for m in resp.json().get("data", []):
            mid = m.get("id")
            if not mid:
                continue
            win = m.get("max_model_len") or (m.get("model_info") or {}).get("max_input_tokens")
            out[mid] = int(win) if isinstance(win, int | float) else None
        self._windows = {k: v for k, v in out.items() if v is not None}
        return out

    async def context_window(self, alias: ModelAlias | str) -> int | None:
        if self._windows is None:
            try:
                await self.list_models()
            except Exception:
                self._windows = {}
        assert self._windows is not None
        return self._windows.get(self.config.model_name(alias))

    async def count_tokens(
        self, alias: ModelAlias | str, messages: Sequence[Mapping[str, Any]]
    ) -> int | None:
        """Exact prompt token count from the server's ``/tokenize`` (vLLM); None when it has none."""
        import httpx

        if self._tokenize_supported is False:
            return None
        payload = {"model": self.config.model_name(alias), "messages": list(messages)}
        try:
            resp = await self._http.post(
                f"{self.root_url}/tokenize",
                content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"content-type": "application/json; charset=utf-8"},
            )
        except httpx.HTTPError:
            return None
        if resp.status_code in (404, 405, 501):
            self._tokenize_supported = False
            return None
        if resp.status_code != 200:
            return None
        self._tokenize_supported = True
        data = resp.json()
        count = data.get("count")
        if count is None and isinstance(data.get("tokens"), list):
            count = len(data["tokens"])
        return int(count) if count is not None else None

    async def _preflight(self, alias: str, messages: list[dict[str, Any]], max_tokens: int) -> None:
        window = await self.context_window(alias)
        if not window:
            return
        text = "\n".join(
            m["content"] if isinstance(m["content"], str) else json.dumps(m["content"]) for m in messages
        )
        if estimate_tokens(text) + max_tokens <= window * self.config.preflight_ratio:
            return
        exact = await self.count_tokens(alias, messages)
        if exact is not None and exact + max_tokens > window:
            raise ContextTooLong(
                l1_reason(
                    "model_context_exceeded",
                    f"prompt {exact} + max_tokens {max_tokens} exceeds window {window}",
                    alias=alias,
                    prompt_tokens=exact,
                    window=window,
                )
            )

    # -- completions ---------------------------------------------------------------------------------

    def family_for(self, alias: ModelAlias | str, served_model: str | None) -> str:
        if served_model:
            if served_model in self.config.model_families:
                return self.config.model_families[served_model]
            fam = infer_family(served_model)
            if fam:
                return fam
        declared = self.config.declared_family(alias)
        if declared:
            return declared
        fam = infer_family(self.config.model_name(alias))
        return fam or "unknown"

    async def complete(
        self,
        alias: ModelAlias | str,
        messages: list[dict[str, Any]],
        schema: Mapping[str, Any],
        *,
        schema_name: str = "output",
        desk_id: str | None = None,
        step: str | None = None,
        item: str | None = None,
        session: str | None = None,
        prompt_version: str | None = None,
        max_tokens: int | None = None,
    ) -> Completion:
        """One schema-constrained chat completion (with transport retries). Content is not validated."""
        alias_s = str(alias)
        alias_enum = ModelAlias(alias_s)  # ValueError for an alias outside the contract
        model = self.config.model_name(alias_s)
        mt = max_tokens or self.config.max_tokens
        session = session or f"{desk_id or '-'}:{step or '-'}"
        await self._preflight(alias_s, messages, mt)
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": mt,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": re.sub(r"[^A-Za-z0-9_-]", "_", schema_name)[:64],
                    "schema": schema,
                    "strict": True,
                },
            },
        }
        if self.config.send_metadata:
            payload["metadata"] = {
                k: v for k, v in {"desk_id": desk_id, "step": step, "item": item}.items() if v
            }
        headers = {"x-forge-session": session if session.isascii() else quote(session, safe=":")}
        for name, val in (("x-desk-id", desk_id), ("x-desk-step", step), ("x-desk-item", item)):
            if val:
                headers[name] = val if val.isascii() else quote(val, safe="")
        body, latency, attempt_no = await self._post_json(
            f"{self.base_url}/chat/completions",
            payload,
            headers,
            alias=alias_s,
            requested_model=model,
            tags=(desk_id, step, item),
            session=session,
        )
        served = str(body.get("model") or model)
        choices = body.get("choices") or []
        msg = (choices[0].get("message") if choices else None) or {}
        content = msg.get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        usage = body.get("usage") or {}
        tin = int(usage.get("prompt_tokens") or 0)
        tout = int(usage.get("completion_tokens") or 0)
        family = self.family_for(alias_s, served)
        self._record(
            CallRecord(
                alias=alias_s,
                requested_model=model,
                served_model=served,
                family=family,
                latency_s=latency,
                tokens_in=tin,
                tokens_out=tout,
                status=200,
                outcome="ok",
                transport_attempt=attempt_no,
                desk_id=desk_id,
                step=step,
                item=item,
                session=session,
            )
        )
        info = ModelInfo(
            alias=alias_enum,
            model=served,
            family=family if re.fullmatch(r"[a-z][a-z0-9_-]*", family) else "unknown",
            prompt_version=prompt_version,
        )
        return Completion(
            content=content if isinstance(content, str) else "",
            model=info,
            tokens_in=tin,
            tokens_out=tout,
            latency_s=latency,
            finish_reason=choices[0].get("finish_reason") if choices else None,
        )

    # -- ModelClient protocol (async flavour) --------------------------------------------------------

    async def json(
        self,
        alias: ModelAlias,
        system: str,
        user: str,
        schema: Mapping[str, Any],
        images: Sequence[bytes] | None = None,
        *,
        desk_id: str | None = None,
        step: str | None = None,
        item: str | None = None,
    ) -> tuple[Mapping[str, Any], ModelInfo, int, int]:
        """One call, validated. Raises ModelOutputInvalid on parse or schema failure (no retry here;
        ``run_step`` does the retry and escalation)."""
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content(user, images)},
        ]
        comp = await self.complete(
            alias, messages, schema, schema_name=step or "output", desk_id=desk_id, step=step, item=item
        )
        problems = check_completion(comp, schema)
        if problems:
            raise ModelOutputInvalid(
                l1_reason(
                    "model_output_invalid", "; ".join(problems), alias=str(alias), model=comp.model.model
                )
            )
        value = parse_json_content(comp.content)
        return value, comp.model, comp.tokens_in, comp.tokens_out

    async def run_step(
        self,
        step: StepSpec,
        inputs: Mapping[str, Any],
        *,
        desk_id: str | None = None,
        item: str | None = None,
    ) -> StepResult:
        """Validate, retry once with the error, escalate along the ladder; raise NeedsPerson at the end."""
        from desk.llm.steps import run_step

        return await run_step(self, step, inputs, desk_id=desk_id, item=item)


def check_completion(comp: Completion, schema: Mapping[str, Any]) -> list[str]:
    """Problems with a completion's content: truncation, parse errors, schema errors. Empty when valid."""
    if comp.finish_reason == "length":
        return ["the reply was cut off at max_tokens (finish_reason=length)"]
    try:
        value = parse_json_content(comp.content)
    except OutputParseError as e:
        return [str(e)]
    return validate_output(value, schema)


# ---------------------------------------------------------------------------
# Sync facade implementing desk.interfaces.ModelClient
# ---------------------------------------------------------------------------


class SyncGatewayClient:
    """Blocking facade over GatewayClient (the frozen ``ModelClient`` protocol is synchronous).

    Runs one private event loop on a daemon thread; safe to call from many threads."""

    def __init__(self, config: GatewayConfig, **kwargs: Any) -> None:
        check_base_url(config.base_url, config.allowed_hosts)  # refuse before starting a thread
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="desk-llm", daemon=True)
        self._thread.start()

        async def make() -> GatewayClient:
            return GatewayClient(config, **kwargs)

        self.inner: GatewayClient = self._call(make())

    def _call(self, coro: Awaitable[T]) -> T:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()  # type: ignore[arg-type]

    @property
    def records(self) -> deque[CallRecord]:
        return self.inner.records

    def close(self) -> None:
        if self._loop.is_closed():
            return
        self._call(self.inner.aclose())
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
        self._loop.close()

    def __enter__(self) -> SyncGatewayClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def json(
        self,
        alias: ModelAlias,
        system: str,
        user: str,
        schema: Mapping[str, Any],
        images: Sequence[bytes] | None = None,
        *,
        desk_id: str | None = None,
        step: str | None = None,
        item: str | None = None,
    ) -> tuple[Mapping[str, Any], ModelInfo, int, int]:
        return self._call(
            self.inner.json(alias, system, user, schema, images, desk_id=desk_id, step=step, item=item)
        )

    def run_step(
        self,
        step: StepSpec,
        inputs: Mapping[str, Any],
        *,
        desk_id: str | None = None,
        item: str | None = None,
    ) -> StepResult:
        return self._call(self.inner.run_step(step, inputs, desk_id=desk_id, item=item))

    def run(self, coro: Awaitable[T]) -> T:
        """Run any coroutine of the inner client (e.g. ``steps.run_step_outcome``) on its loop."""
        return self._call(coro)


__all__ = [
    "CallRecord",
    "CheckerFamilyRefused",
    "Completion",
    "ContextTooLong",
    "GatewayAuthError",
    "GatewayClient",
    "GatewayConfig",
    "GatewayError",
    "GatewayUnavailable",
    "ModelOutputInvalid",
    "NeedsPerson",
    "OutputParseError",
    "SyncGatewayClient",
    "check_base_url",
    "check_completion",
    "estimate_tokens",
    "infer_family",
    "l1_reason",
    "parse_json_content",
    "strip_reasoning",
    "user_content",
    "validate_output",
]

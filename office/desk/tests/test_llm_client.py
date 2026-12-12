"""L1: gateway client - allowlist, request shape, retries, timeouts, context, parsing, records."""

from __future__ import annotations

import json
from typing import Any

import pytest
from llm_helpers import INVOICE_SCHEMA, STEP, Sleeps, arun, make_client, make_config

from desk.interfaces import ModelClient, ModelOutputInvalid, UrlNotAllowed
from desk.llm.client import (
    ContextTooLong,
    GatewayAuthError,
    GatewayClient,
    GatewayConfig,
    GatewayError,
    GatewayUnavailable,
    OutputParseError,
    SyncGatewayClient,
    check_base_url,
    estimate_tokens,
    infer_family,
    parse_json_content,
    strip_reasoning,
)
from desk.llm.fake_gateway import FakeGateway, FakeModel
from desk.types import ModelAlias, ReasonCode

GOOD = {"total": "48500000", "supplier": "Acme"}


def call_json(gw: FakeGateway, sleeps: Sleeps | None = None, user: str = "invoice text", **kw: Any) -> Any:
    async def go() -> Any:
        async with make_client(gw, sleeps, **kw) as c:
            return await c.json(
                ModelAlias.fast, "sys", user, INVOICE_SCHEMA, desk_id="d1", step="s1", item="i1"
            )

    return arun(go())


# ---------------------------------------------------------------------------
# On-prem allowlist
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:4000/v1",
        "http://localhost:4000/v1",
        "http://10.1.2.3/v1",
        "https://192.168.1.75:4000/v1",
        "http://172.16.0.9/v1",
        "http://[::1]:4000/v1",
        "http://[fd00::5]/v1",
    ],
)
def test_private_and_loopback_urls_are_allowed(url: str) -> None:
    assert check_base_url(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "https://api.openai.com/v1",
        "https://api.anthropic.com",
        "http://8.8.8.8/v1",
        "http://169.254.169.254/latest",  # cloud metadata, link-local
        "http://0.0.0.0:4000/v1",
        "http://[::ffff:8.8.8.8]/v1",
        "http://litellm:4000/v1",  # unknown single-label name, not allow-listed
        "ftp://10.0.0.1/v1",
        "http://user:pw@10.0.0.1/v1",
        "http:///v1",
    ],
)
def test_public_unknown_and_odd_urls_are_refused(url: str) -> None:
    with pytest.raises(UrlNotAllowed) as e:
        check_base_url(url)
    assert e.value.reason.params["l1_code"] == "url_not_allowed"
    assert e.value.reason.code == ReasonCode.op_not_allowed


def test_allowlisted_names_exact_and_suffix() -> None:
    assert check_base_url("http://litellm:4000/v1", ["litellm"])
    assert check_base_url("http://gw.ai.corp.internal/v1", [".corp.internal"])
    with pytest.raises(UrlNotAllowed):
        check_base_url("http://corp.internal/v1", [".corp.internal"])  # suffix entry needs a sub-name
    with pytest.raises(UrlNotAllowed):
        check_base_url("http://evilcorp.internal/v1", [".corp.internal"])
    with pytest.raises(UrlNotAllowed):  # allow-listing never makes a public literal acceptable
        check_base_url("http://8.8.8.8/v1", ["8.8.8.8"])


def test_clients_refuse_bad_urls_at_construction() -> None:
    with pytest.raises(UrlNotAllowed):
        GatewayClient(GatewayConfig(base_url="https://api.openai.com/v1"))
    with pytest.raises(UrlNotAllowed):
        SyncGatewayClient(GatewayConfig(base_url="https://api.openai.com/v1"))


def test_config_from_env() -> None:
    cfg = GatewayConfig.from_env(
        {
            "DESK_LLM_BASE_URL": "http://litellm:4000/v1",
            "DESK_LLM_API_KEY": "sk-local",
            "DESK_LLM_ALLOWED_HOSTS": "litellm, .corp.internal",
            "DESK_LLM_TIMEOUT_S": "30",
            "DESK_LLM_ALIAS_MODELS": "fast=desk-extract,check=desk-check",
            "DESK_LLM_ALIAS_FAMILIES": "fast=qwen,check=glm",
        }
    )
    assert cfg.allowed_hosts == ("litellm", ".corp.internal")
    assert cfg.timeout_s == 30.0
    assert cfg.model_name(ModelAlias.fast) == "desk-extract"
    assert cfg.model_name(ModelAlias.build) == "build"
    assert cfg.declared_family("check") == "glm"
    assert check_base_url(cfg.base_url, cfg.allowed_hosts)


# ---------------------------------------------------------------------------
# Request shape and records
# ---------------------------------------------------------------------------


def test_request_is_schema_constrained_temperature_zero_without_tools() -> None:
    gw = FakeGateway(models=[FakeModel(id="desk-extract", served_model="Qwen4-35B-A3B")])
    gw.reply("desk-extract", GOOD)
    out, info, tin, tout = call_json(gw, api_key="sk-local", alias_models={"fast": "desk-extract"})
    assert out == GOOD
    assert (info.alias, info.model, info.family) == (ModelAlias.fast, "Qwen4-35B-A3B", "qwen")
    assert tin > 0 and tout > 0
    [req] = gw.requests_to("chat")
    body = req.body
    assert body["model"] == "desk-extract"
    assert body["temperature"] == 0
    assert body["stream"] is False
    assert "tools" not in body and "tool_choice" not in body
    rf = body["response_format"]
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"] == INVOICE_SCHEMA
    assert body["metadata"] == {"desk_id": "d1", "step": "s1", "item": "i1"}
    assert req.headers["x-forge-session"] == "d1:s1"
    assert (req.headers["x-desk-id"], req.headers["x-desk-step"], req.headers["x-desk-item"]) == (
        "d1",
        "s1",
        "i1",
    )
    assert req.headers["authorization"] == "***"  # sent, and masked in the fake's log


def test_records_every_call_with_model_family_latency_tokens() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=503, times=1)
    gw.reply("fast", GOOD)
    seen = []

    async def go() -> GatewayClient:
        c = GatewayClient(make_config(), transport=gw.transport(), sleep=Sleeps(), on_call=seen.append)
        await c.json(ModelAlias.fast, "s", "u", INVOICE_SCHEMA, step="s1")
        await c.aclose()
        return c

    c = arun(go())
    recs = list(c.records)
    assert [r.outcome for r in recs] == ["retryable_error", "ok"]
    assert seen == recs
    ok = recs[-1]
    assert (ok.served_model, ok.family, ok.status, ok.transport_attempt) == ("Qwen4-35B-A3B", "qwen", 200, 2)
    assert ok.tokens_in > 0 and ok.tokens_out > 0 and ok.latency_s >= 0


def test_non_ascii_tags_are_percent_encoded_in_headers() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD)

    async def go() -> None:
        async with make_client(gw) as c:
            await c.json(ModelAlias.fast, "s", "u", INVOICE_SCHEMA, desk_id="خرید", step="s1")

    arun(go())
    [req] = gw.requests_to("chat")
    assert req.headers["x-desk-id"] == "%D8%AE%D8%B1%DB%8C%D8%AF"
    assert req.headers["x-forge-session"] == "%D8%AE%D8%B1%DB%8C%D8%AF:s1"
    assert req.body["metadata"]["desk_id"] == "خرید"


def test_images_are_sent_as_data_urls() -> None:
    gw = FakeGateway()
    gw.reply("vlm", GOOD)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 10

    async def go() -> None:
        async with make_client(gw) as c:
            await c.json(ModelAlias.vlm, "s", "read this", INVOICE_SCHEMA, images=[png, b"\xff\xd8\xff"])

    arun(go())
    [req] = gw.requests_to("chat")
    parts = req.body["messages"][1]["content"]
    assert parts[0] == {"type": "text", "text": "read this"}
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert parts[2]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "[image]" in req.prompt_text


def test_persian_and_arabic_round_trip_unescaped() -> None:
    gw = FakeGateway()
    reply = {"total": "48500000", "supplier": "شركة الأفق للتجارة / شرکت افق"}
    gw.reply("fast", reply, contains="فاکتور شماره ۱۲۳")
    out, *_ = call_json(gw, user="فاکتور شماره ۱۲۳ — مبلغ ۴۸٬۵۰۰٬۰۰۰ ریال؛ المورد: شركة الأفق")
    assert out == reply
    [req] = gw.requests_to("chat")
    assert "مبلغ ۴۸٬۵۰۰٬۰۰۰ ریال" in req.body["messages"][1]["content"]


def test_unknown_alias_is_refused() -> None:
    gw = FakeGateway()

    async def go() -> None:
        async with make_client(gw) as c:
            await c.complete("gpt-4o", [{"role": "user", "content": "x"}], INVOICE_SCHEMA)

    with pytest.raises(ValueError):
        arun(go())
    assert gw.requests == []


# ---------------------------------------------------------------------------
# Retries, timeouts, errors
# ---------------------------------------------------------------------------


def test_429_is_retried_honouring_retry_after() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=429, retry_after_s=3, times=2)
    gw.reply("fast", GOOD)
    sleeps = Sleeps()
    out, *_ = call_json(gw, sleeps)
    assert out == GOOD
    assert sleeps == [3.0, 3.0]
    assert len(gw.requests_to("chat")) == 3


def test_backoff_grows_and_is_capped() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=502, times=None)
    sleeps = Sleeps()
    with pytest.raises(GatewayUnavailable) as e:
        call_json(gw, sleeps, backoff_base_s=1.0, backoff_max_s=3.0, max_retries=3)
    assert len(sleeps) == 3
    assert 0.5 <= sleeps[0] <= 1.0 and 1.0 <= sleeps[1] <= 2.0 and 2.0 <= sleeps[2] <= 3.0
    assert e.value.status == 502
    assert e.value.reason.params["l1_code"] == "model_unavailable"


def test_5xx_exhausts_retries_then_unavailable() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=500, times=None)
    with pytest.raises(GatewayUnavailable):
        call_json(gw, max_retries=2)
    assert len(gw.requests_to("chat")) == 3


def test_timeout_is_retried_then_unavailable() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, delay_s=1.0, times=None)
    with pytest.raises(GatewayUnavailable) as e:
        call_json(gw, timeout_s=0.05, max_retries=1)
    assert "timed out" in e.value.reason.message
    assert e.value.status is None


def test_timeout_then_success() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, delay_s=1.0, times=1)
    gw.reply("fast", GOOD)
    out, *_ = call_json(gw, timeout_s=0.1)
    assert out == GOOD


def test_server_context_error_is_not_retried() -> None:
    gw = FakeGateway()
    gw.reply("fast", context_length_error=True)
    with pytest.raises(ContextTooLong) as e:
        call_json(gw)
    assert len(gw.requests_to("chat")) == 1
    assert e.value.reason.params["l1_code"] == "model_context_exceeded"


def test_auth_failure_is_loud() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=401, error_message="bad key")
    with pytest.raises(GatewayAuthError):
        call_json(gw)
    assert len(gw.requests_to("chat")) == 1


def test_missing_model_is_a_non_retryable_error() -> None:
    gw = FakeGateway(models=[FakeModel(id="build")])
    with pytest.raises(GatewayError) as e:
        call_json(gw)
    assert e.value.status == 404
    assert len(gw.requests_to("chat")) == 1


def test_connection_refused_is_unavailable() -> None:
    import httpx

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async def go() -> None:
        c = GatewayClient(make_config(max_retries=1), transport=httpx.MockTransport(refuse), sleep=Sleeps())
        try:
            await c.json(ModelAlias.fast, "s", "u", INVOICE_SCHEMA)
        finally:
            await c.aclose()

    with pytest.raises(GatewayUnavailable):
        arun(go())


# ---------------------------------------------------------------------------
# Context window: /v1/models, /tokenize, pre-flight
# ---------------------------------------------------------------------------


def test_list_models_reports_max_model_len() -> None:
    gw = FakeGateway()

    async def go() -> dict[str, int | None]:
        async with make_client(gw) as c:
            return await c.list_models()

    models = arun(go())
    assert models["fast"] == 32768 and models["build"] == 131072


def test_tokenize_used_when_present_and_skipped_when_absent() -> None:
    async def count(gw: FakeGateway) -> tuple[int | None, int | None]:
        async with make_client(gw) as c:
            msgs = [{"role": "user", "content": "abcd" * 10 + "سلام"}]
            return await c.count_tokens("fast", msgs), await c.count_tokens("fast", msgs)

    assert arun(count(FakeGateway())) == (14, 14)
    gw = FakeGateway(tokenize=False)
    assert arun(count(gw)) == (None, None)


def test_preflight_refuses_without_calling_the_model() -> None:
    gw = FakeGateway(models=[FakeModel(id="fast", served_model="Qwen4", max_model_len=600)])
    with pytest.raises(ContextTooLong) as e:
        call_json(gw, user="ب" * 200, max_tokens=512)
    assert gw.requests_to("chat") == []
    assert len(gw.requests_to("tokenize")) == 1
    assert e.value.reason.params["window"] == 600


def test_preflight_skips_tokenize_when_far_below_window() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD)
    call_json(gw)
    assert gw.requests_to("tokenize") == []


def test_without_tokenize_the_server_error_still_classifies() -> None:
    gw = FakeGateway(models=[FakeModel(id="fast", max_model_len=600)], tokenize=False)
    gw.reply("fast", GOOD, times=None)
    with pytest.raises(ContextTooLong):
        call_json(gw, user="ب" * 200, max_tokens=512)
    assert len(gw.requests_to("chat")) == 1
    assert gw.pending() == []  # the over-long request consumed no scripted rule


# ---------------------------------------------------------------------------
# Output parsing and validation
# ---------------------------------------------------------------------------


def test_think_spans_and_fences_are_stripped() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, think="جمع کل ۴۸٬۵۰۰٬۰۰۰ است")
    out, *_ = call_json(gw)
    assert out == GOOD
    assert strip_reasoning('reasoning here</think>\n{"a":1}') == '{"a":1}'
    assert strip_reasoning('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert strip_reasoning('<THINK>x</THINK> {"a":1} ') == '{"a":1}'


@pytest.mark.parametrize(
    "content",
    [
        '{"total": "1", "supplier": "A"',  # truncated
        '{"total": "1", "supplier": "A"} trailing words',
        'Here it is: {"total": "1", "supplier": "A"}',
        '{"total": NaN, "supplier": "A"}',
        '{"total": "1", "total": "2", "supplier": "A"}',
        "<think>still thinking",
        "",
    ],
)
def test_unclean_output_is_rejected_not_repaired(content: str) -> None:
    with pytest.raises(OutputParseError):
        parse_json_content(content)
    gw = FakeGateway()
    gw.reply("fast", content)
    with pytest.raises(ModelOutputInvalid) as e:
        call_json(gw)
    assert e.value.reason.params["l1_code"] == "model_output_invalid"


def test_schema_violation_is_invalid_even_if_server_claims_guided_decoding() -> None:
    gw = FakeGateway()
    gw.reply("fast", {"total": "48,500,000", "supplier": "Acme"})
    with pytest.raises(ModelOutputInvalid) as e:
        call_json(gw)
    assert "total" in e.value.reason.message


def test_truncated_reply_is_invalid() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, finish_reason="length")
    with pytest.raises(ModelOutputInvalid) as e:
        call_json(gw)
    assert "finish_reason=length" in e.value.reason.message


# ---------------------------------------------------------------------------
# Families and estimates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "family"),
    [
        ("Qwen4-35B-A3B", "qwen"),
        ("hosted_vllm/Qwen3.8-27B", "qwen"),
        ("GLM-5.3-Flash", "glm"),
        ("zai-org/glm-5.3-flash-fp8", "glm"),
        ("DeepSeek-V4.1-Flash", "deepseek"),
        ("moonshotai/Kimi-K3.1-Pro", "kimi"),
        ("google/gemma-4-27b-it", "gemma"),
        ("meta-llama/Llama-4", "llama"),
        ("delphi-7b", None),
        ("desk-extract", None),
    ],
)
def test_infer_family(model: str, family: str | None) -> None:
    assert infer_family(model) == family


def test_family_resolution_order() -> None:
    gw = FakeGateway()
    c = make_client(gw, model_families={"house-model-v2": "glm"})
    assert c.family_for("fast", "house-model-v2") == "glm"  # explicit map wins
    assert c.family_for("fast", "GLM-5.3") == "glm"  # served id beats declared family
    assert c.family_for("fast", "desk-extract") == "qwen"  # unrecognisable: declared family
    c2 = make_client(gw, alias_families={})
    assert c2.family_for("fast", "desk-extract") == "unknown"
    arun(c.aclose())
    arun(c2.aclose())


def test_estimate_tokens_counts_arabic_script_heavier() -> None:
    assert estimate_tokens("abcd" * 4) == 4
    assert estimate_tokens("سلام") == 4
    assert estimate_tokens("") == 0


# ---------------------------------------------------------------------------
# Sync facade (the frozen ModelClient protocol)
# ---------------------------------------------------------------------------


def test_sync_facade_implements_model_client() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, times=2)
    with SyncGatewayClient(make_config(), transport=gw.transport(), sleep=Sleeps()) as c:
        assert isinstance(c, ModelClient)
        out, info, _, _ = c.json(ModelAlias.fast, "s", "u", INVOICE_SCHEMA)
        assert out == GOOD and info.family == "qwen"
        res = c.run_step(STEP, {"text": "invoice"}, desk_id="d1", item="i1")
        assert res.output == GOOD and res.attempts == 1
        assert len(c.records) == 2
    body = json.dumps(gw.requests_to("chat")[1].body)
    assert "extract_invoice" in body

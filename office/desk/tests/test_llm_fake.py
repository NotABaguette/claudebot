"""L1: the fake gateway - every scripted behaviour, both APIs, in-process and over real HTTP."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from llm_helpers import INVOICE_SCHEMA, STEP, arun, make_config, require_local_bind

from desk.llm.client import GatewayClient, GatewayUnavailable
from desk.llm.fake_gateway import FakeGateway, FakeModel, FakeReply, FakeRule, fake_token_count
from desk.llm.steps import StepSuccess, run_step_outcome
from desk.types import ModelAlias

GOOD = {"total": "48500000", "supplier": "Acme"}


def post(
    gw: FakeGateway, path: str, body: Any, headers: dict[str, str] | None = None
) -> tuple[int, Any, dict[str, str]]:
    raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
    r = gw.handle("POST", path, headers or {}, raw)
    ctype = r.headers.get("content-type", "")
    parsed = json.loads(r.body) if ctype.startswith("application/json") else r.body.decode()
    return r.status, parsed, r.headers


def chat(
    gw: FakeGateway, model: str = "fast", text: str = "hello", **extra: Any
) -> tuple[int, Any, dict[str, str]]:
    return post(
        gw, "/v1/chat/completions", {"model": model, "messages": [{"role": "user", "content": text}], **extra}
    )


def content(body: Any) -> str:
    return body["choices"][0]["message"]["content"]


# ---------------------------------------------------------------------------
# Models, tokenize
# ---------------------------------------------------------------------------


def test_models_list_has_max_model_len() -> None:
    gw = FakeGateway(models=[FakeModel(id="fast", served_model="Qwen4", max_model_len=32768)])
    r = gw.handle("GET", "/v1/models", {}, b"")
    data = json.loads(r.body)["data"]
    assert data == [
        {"id": "fast", "object": "model", "owned_by": "fake", "root": "Qwen4", "max_model_len": 32768}
    ]


def test_token_count_rule() -> None:
    assert fake_token_count("") == 0
    assert fake_token_count("abcde") == 2
    assert fake_token_count("سلام ۱۲") == 7  # 6 non-ASCII + 1 space -> 6 + ceil(1/4)


def test_tokenize_and_its_absence() -> None:
    gw = FakeGateway()
    status, body, _ = post(
        gw, "/tokenize", {"model": "fast", "messages": [{"role": "user", "content": "abcdefgh"}]}
    )
    assert (
        status == 200 and body["count"] == 2 and body["max_model_len"] == 32768 and len(body["tokens"]) == 2
    )
    assert post(gw, "/v1/tokenize", {"model": "fast", "prompt": "abcd"})[1]["count"] == 1
    gw.tokenize_enabled = False
    assert post(gw, "/tokenize", {"model": "fast", "prompt": "x"})[0] == 404


def test_anthropic_count_tokens() -> None:
    gw = FakeGateway()
    status, body, _ = post(
        gw,
        "/v1/messages/count_tokens",
        {"model": "build", "system": "abcd", "messages": [{"role": "user", "content": "سلام"}]},
    )
    assert status == 200 and body == {"input_tokens": 6}  # "abcd\nسلام": ceil(5/4) + 4


# ---------------------------------------------------------------------------
# Matching and scripting
# ---------------------------------------------------------------------------


def test_canned_reply_by_alias_with_compact_unicode_json() -> None:
    gw = FakeGateway()
    gw.reply("fast", {"supplier": "شرکت افق", "total": "۴۸۵"})
    status, body, _ = chat(gw)
    assert status == 200
    assert content(body) == '{"supplier":"شرکت افق","total":"۴۸۵"}'
    assert body["model"] == "Qwen4-35B-A3B"
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"]["completion_tokens"] == fake_token_count(content(body))


def test_rules_fire_in_order_and_run_out() -> None:
    gw = FakeGateway()
    gw.reply("fast", "one", times=1)
    gw.reply("fast", "two", times=2)
    gw.reply("fast", "forever", times=None)
    got = [content(chat(gw)[1]) for _ in range(5)]
    assert got == ["one", "two", "two", "forever", "forever"]
    assert gw.pending() == []
    gw.reply("build", "unused")
    assert len(gw.pending()) == 1


def test_matching_by_model_prompt_regex_header_and_endpoint() -> None:
    gw = FakeGateway()
    gw.reply("fast", "by-alias")
    gw.reply(None, "by-substring", contains="فاکتور")
    gw.reply(None, "by-regex", regex=r"INV-\d{4}")
    gw.add(FakeRule(header={"x-forge-session": "s-1"}, reply=FakeReply(content="by-header")))
    gw.reply(None, "by-endpoint", endpoint="messages")
    assert content(chat(gw, "build", "فاکتور خرید")[1]) == "by-substring"
    assert content(chat(gw, "build", "ref INV-2026")[1]) == "by-regex"
    assert content(chat(gw, "fast", "x")[1]) == "by-alias"
    _, body, _ = post(
        gw, "/v1/chat/completions", {"model": "build", "messages": []}, {"X-Forge-Session": "s-1"}
    )
    assert content(body) == "by-header"
    _, msg, _ = post(
        gw,
        "/v1/messages",
        {"model": "build", "max_tokens": 10, "messages": [{"role": "user", "content": "x"}]},
    )
    assert msg["content"][0]["text"] == "by-endpoint"


def test_unscripted_request_is_a_clear_400_and_default_reply_applies() -> None:
    gw = FakeGateway()
    status, body, _ = chat(gw)
    assert status == 400 and body["error"]["type"] == "fake_unscripted"
    gw.default = FakeReply(content="fallback")
    assert content(chat(gw)[1]) == "fallback"


def test_unknown_model_is_404() -> None:
    gw = FakeGateway()
    status, body, _ = chat(gw, model="gpt-4o")
    assert status == 404 and "does not exist" in body["error"]["message"]


def test_malformed_json_and_think_and_reasoning_content() -> None:
    gw = FakeGateway()
    gw.reply("fast", '{"total": "1",')
    gw.reply("fast", GOOD, think="جمع سطرها", reasoning_content="separate reasoning")
    assert content(chat(gw)[1]) == '{"total": "1",'
    body = chat(gw)[1]
    assert content(body).startswith("<think>جمع سطرها</think>{")
    assert body["choices"][0]["message"]["reasoning_content"] == "separate reasoning"


def test_errors_429_5xx_with_retry_after() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=429, retry_after_s=2)
    gw.reply("fast", status=503, error_message="pool down")
    status, body, headers = chat(gw)
    assert status == 429 and headers["retry-after"] == "2" and body["error"]["type"] == "rate_limit_error"
    status, body, _ = chat(gw)
    assert status == 503 and body["error"]["message"] == "pool down"


def test_delay_truncation_served_model_and_usage_overrides() -> None:
    gw = FakeGateway()
    gw.reply(
        "fast",
        GOOD,
        delay_s=0.25,
        finish_reason="length",
        served_model="Other-7B",
        usage={"prompt_tokens": 7, "completion_tokens": 9},
    )
    r = gw.handle("POST", "/v1/chat/completions", {}, json.dumps({"model": "fast", "messages": []}).encode())
    assert r.delay_s == 0.25
    body = json.loads(r.body)
    assert body["model"] == "Other-7B"
    assert body["choices"][0]["finish_reason"] == "length"
    assert body["usage"] == {"prompt_tokens": 7, "completion_tokens": 9, "total_tokens": 16}


def test_in_process_delay_really_waits() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, delay_s=0.2)

    async def go() -> float:
        async with httpx.AsyncClient(transport=gw.transport()) as c:
            t0 = time.perf_counter()
            await c.post("http://fake.internal/v1/chat/completions", json={"model": "fast", "messages": []})
            return time.perf_counter() - t0

    assert arun(go()) >= 0.19
    with httpx.Client(transport=gw.transport()) as c:  # sync transport path
        gw.reply("fast", GOOD)
        assert (
            c.post(
                "http://fake.internal/v1/chat/completions", json={"model": "fast", "messages": []}
            ).status_code
            == 200
        )


def test_context_window_natural_and_forced() -> None:
    gw = FakeGateway(models=[FakeModel(id="fast", max_model_len=100)])
    gw.reply("fast", "ok", times=None)
    status, body, _ = chat(gw, text="ک" * 80, max_tokens=50)
    assert status == 400
    assert body["error"]["code"] == "context_length_exceeded"
    assert "maximum context length is 100 tokens" in body["error"]["message"]
    assert gw.requests[-1].rule_index is None  # did not consume the rule
    assert content(chat(gw, text="short", max_tokens=10)[1]) == "ok"
    gw.reply("fast", context_length_error=True)
    gw2 = FakeGateway()
    gw2.reply("fast", context_length_error=True)
    assert chat(gw2)[0] == 400


def test_bad_body_and_unknown_route() -> None:
    gw = FakeGateway()
    assert post(gw, "/v1/chat/completions", b"{not json")[0] == 400
    assert post(gw, "/v1/chat/completions", [1, 2])[0] == 400
    assert gw.handle("GET", "/v1/nothing", {}, b"").status == 404


# ---------------------------------------------------------------------------
# Streaming and the Anthropic API
# ---------------------------------------------------------------------------


def test_chat_streaming() -> None:
    gw = FakeGateway()
    gw.reply("fast", "سلام")
    status, text, headers = chat(gw, stream=True, stream_options={"include_usage": True})
    assert status == 200 and headers["content-type"].startswith("text/event-stream")
    events = [line[6:] for line in text.split("\n\n") if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    chunks = [json.loads(e) for e in events[:-1]]
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"]) == "سلام"
    assert chunks[-1]["usage"]["completion_tokens"] == 4


def test_anthropic_messages() -> None:
    gw = FakeGateway()
    gw.reply("build", "مرحبا", endpoint="messages")
    status, body, _ = post(
        gw,
        "/v1/messages",
        {
            "model": "build",
            "max_tokens": 100,
            "system": [{"type": "text", "text": "be brief"}],
            "messages": [{"role": "user", "content": "hi"}],
        },
        {"x-api-key": "secret", "anthropic-version": "2023-06-01"},
    )
    assert status == 200
    assert body["type"] == "message" and body["model"] == "GLM-5.3-Flash"
    assert body["content"] == [{"type": "text", "text": "مرحبا"}]
    assert body["stop_reason"] == "end_turn"
    assert body["usage"]["output_tokens"] == 5
    req = gw.requests[-1]
    assert req.headers["x-api-key"] == "***"
    assert req.prompt_text == "be brief\nhi"


def test_anthropic_errors_and_streaming() -> None:
    gw = FakeGateway()
    gw.reply("build", status=429, endpoint="messages")
    gw.reply("build", "abc", endpoint="messages", finish_reason="length")
    status, body, _ = post(gw, "/v1/messages", {"model": "build", "max_tokens": 5, "messages": []})
    assert status == 429 and body == {
        "type": "error",
        "error": {"type": "rate_limit_error", "message": "scripted HTTP 429"},
    }
    status, text, _ = post(
        gw, "/v1/messages", {"model": "build", "max_tokens": 5, "messages": [], "stream": True}
    )
    names = [line[7:] for line in text.split("\n") if line.startswith("event: ")]
    assert names == [
        "message_start",
        "content_block_start",
        "content_block_delta",
        "content_block_stop",
        "message_delta",
        "message_stop",
    ]
    assert '"stop_reason": "max_tokens"' in text or '"stop_reason":"max_tokens"' in text


# ---------------------------------------------------------------------------
# Log and control endpoints
# ---------------------------------------------------------------------------


def test_request_log_records_everything() -> None:
    gw = FakeGateway()
    gw.reply("fast", "x")
    post(
        gw,
        "/v1/chat/completions",
        {
            "model": "fast",
            "messages": [
                {"role": "system", "content": "sys"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "متن"},
                        {"type": "image_url", "image_url": {"url": "data:"}},
                    ],
                },
            ],
        },
        {"Authorization": "Bearer sk", "X-Forge-Session": "abc"},
    )
    [r] = gw.requests_to("chat", "fast")
    assert r.prompt_text == "sys\nمتن\n[image]"
    assert r.headers["authorization"] == "***" and r.headers["x-forge-session"] == "abc"
    assert r.status == 200 and r.rule_index == 0 and r.seq == 1
    assert r.to_dict()["body"]["model"] == "fast"


def test_control_endpoints_and_script_loading() -> None:
    gw = FakeGateway.from_script(
        {
            "models": [{"id": "fast", "served_model": "Qwen4", "max_model_len": 4096}],
            "rules": [{"model": "fast", "times": None, "reply": {"content": {"a": 1}}}],
            "default": {"content": "dflt"},
            "tokenize": False,
        }
    )
    assert content(chat(gw)[1]) == '{"a":1}'
    assert post(gw, "/tokenize", {"model": "fast"})[0] == 404
    assert post(gw, "/_fake/reset", {})[0] == 200
    assert gw.requests == [] and gw.default is None and gw.tokenize_enabled
    post(gw, "/_fake/rules", [{"model": "fast", "reply": {"content": "via-http"}}])
    assert content(chat(gw)[1]) == "via-http"
    assert (
        gw.handle(
            "PUT", "/_fake/models", {}, json.dumps([{"id": "tiny", "max_model_len": 10}]).encode()
        ).status
        == 200
    )
    assert chat(gw, "fast")[0] == 404
    post(gw, "/_fake/default", {"content": "d2"})
    assert content(chat(gw, "tiny", "a")[1]) == "d2"
    post(gw, "/_fake/tokenize", {"enabled": False})
    assert post(gw, "/tokenize", {"model": "tiny"})[0] == 404
    log = json.loads(gw.handle("GET", "/_fake/requests", {}, b"").body)["requests"]
    assert [r["model"] for r in log] == ["fast", "fast", "tiny"]  # the 404 is logged too
    assert gw.handle("POST", "/_fake/nope", {}, b"").status == 404


# ---------------------------------------------------------------------------
# Real HTTP server and the documented command
# ---------------------------------------------------------------------------


def test_http_server_end_to_end_with_the_client() -> None:
    require_local_bind()
    gw = FakeGateway()
    reply = {"total": "48500000", "supplier": "شركة الأفق"}
    gw.reply("fast", "garbage")
    gw.reply("fast", reply)
    with gw.serve() as srv:
        assert srv.base_url.startswith("http://127.0.0.1:")

        async def go() -> Any:
            cfg = make_config(base_url=srv.base_url, allowed_hosts=())
            async with GatewayClient(cfg) as c:
                windows = await c.list_models()
                res = await run_step_outcome(c, STEP, {"text": "فاکتور ۱۲۳"}, desk_id="d")
                return windows, res

        windows, res = arun(go())
    assert windows["fast"] == 32768
    assert isinstance(res, StepSuccess) and res.result.output == reply and res.result.attempts == 2
    assert gw.requests_to("chat")[0].headers["x-forge-session"] == "d:extract_invoice"


def test_http_server_timeout_and_prompt_shutdown() -> None:
    require_local_bind()
    gw = FakeGateway()
    gw.reply("fast", GOOD, delay_s=30, times=None)
    t0 = time.perf_counter()
    with gw.serve() as srv:

        async def go() -> None:
            async with GatewayClient(make_config(base_url=srv.base_url, timeout_s=0.2, max_retries=0)) as c:
                await c.json(ModelAlias.fast, "s", "u", INVOICE_SCHEMA)

        with pytest.raises(GatewayUnavailable):
            arun(go())
    assert time.perf_counter() - t0 < 10  # a pending 30 s delay does not hold up shutdown


def test_http_control_endpoints_and_anthropic_route() -> None:
    require_local_bind()
    gw = FakeGateway()
    with gw.serve() as srv, httpx.Client(base_url=srv.root_url, trust_env=False) as c:
        assert (
            c.post(
                "/_fake/rules",
                json=[{"model": "build", "endpoint": "messages", "reply": {"content": "سلام"}}],
            ).status_code
            == 200
        )
        r = c.post(
            "/v1/messages",
            json={"model": "build", "max_tokens": 50, "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r.status_code == 200 and r.json()["content"][0]["text"] == "سلام"
        assert c.post("/tokenize", json={"model": "build", "prompt": "abcd"}).json()["count"] == 1
        assert len(c.get("/_fake/requests").json()["requests"]) == 2


def test_command_line_entry_point(tmp_path: Path) -> None:
    require_local_bind()
    script = tmp_path / "script.json"
    script.write_text(
        json.dumps(
            {"rules": [{"model": "fast", "times": None, "reply": {"content": {"ok": "بله"}}}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "desk.llm.fake", "--port", "0", "--script", str(script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=Path(__file__).resolve().parents[1],
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        assert line.startswith("fake gateway on http://127.0.0.1:"), line + (
            proc.stderr.read() if proc.poll() is not None else ""
        )
        base = line.split()[3]
        with httpx.Client(trust_env=False, timeout=5) as c:
            r = c.post(
                f"{base}/chat/completions",
                json={"model": "fast", "messages": [{"role": "user", "content": "x"}]},
            )
        assert r.status_code == 200
        assert json.loads(r.json()["choices"][0]["message"]["content"]) == {"ok": "بله"}
    finally:
        proc.terminate()
        proc.wait(timeout=10)

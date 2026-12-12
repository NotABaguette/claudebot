# desk.llm (L1): model client, step runner, fake gateway

On-prem only: the client talks to the LiteLLM gateway in front of vLLM and refuses every other host.

| Module | Content |
|---|---|
| `client.py` | `GatewayClient` (async, httpx), `SyncGatewayClient` (implements the frozen `ModelClient` protocol), `GatewayConfig`, base-URL allowlist, output parsing, per-call `CallRecord`s |
| `steps.py` | `run_step_outcome` / `run_step`, ladder rules, checker family rule (`require_different_family`, `checker_ladder`, `assert_checker_config`, `run_check_step`) |
| `fake_gateway.py` | `FakeGateway`: scriptable fake of the gateway, in-process (`transport()`) or as a local HTTP server (`serve()`, CLI) |
| `fake.py` | `python -m desk.llm.fake` entry point |

## Client

```python
from desk.llm.client import GatewayClient, GatewayConfig, SyncGatewayClient

cfg = GatewayConfig.from_env()  # DESK_LLM_BASE_URL, DESK_LLM_API_KEY, DESK_LLM_ALLOWED_HOSTS,
# DESK_LLM_TIMEOUT_S, DESK_LLM_ALIAS_MODELS, DESK_LLM_ALIAS_FAMILIES
async with GatewayClient(cfg) as c:
    out, model_info, tokens_in, tokens_out = await c.json(ModelAlias.fast, system, user, schema)
```

- Every call is a chat completion with `response_format: {type: json_schema, strict: true}`,
  `temperature: 0`, no tools, `stream: false`.
- Retries 408/409/425/429/5xx, timeouts and connection errors with exponential backoff plus jitter
  (`max_retries`, `backoff_base_s`, `backoff_max_s`), honouring `Retry-After`. 401/403 raise
  `GatewayAuthError` and are not retried or escalated. A context-length 400 raises `ContextTooLong`.
- Headers: `x-forge-session` (default `<desk>:<step>`, so one step's prompts stick to one replica and
  reuse the prefix cache), `x-desk-id`, `x-desk-step`, `x-desk-item` (non-ASCII values percent-encoded);
  the same tags go into LiteLLM's `metadata` body field (`send_metadata`).
- Pre-flight: when `/v1/models` reports `max_model_len` and a quick estimate comes near the window,
  the exact count comes from vLLM's `/tokenize`; a prompt that cannot fit is refused before the call.
  No `/tokenize` (404/405/501): nothing is refused locally and the server's error is classified instead.
- `client.records` holds a `CallRecord` per HTTP attempt: alias, requested and served model, family,
  latency, tokens, status, outcome, transport attempt, desk/step/item, session. `on_call=` receives each.
- Family per call: `model_families[served_model]`, else inferred from the served id (`qwen`, `glm`,
  `deepseek`, `kimi`, `gemma`, `llama`, `mistral`, `paddle`, `phi`), else `alias_families[alias]`,
  else `unknown`.
- Base URL allowlist: `http`/`https`, no credentials in the URL; `localhost`, loopback and private
  literals (RFC 1918, ULA) pass; link-local (metadata), unspecified, multicast, reserved and public
  addresses never pass; any host name other than `localhost` must be listed in `allowed_hosts`
  (exact, or `.suffix`). Redirects are not followed and proxy environment variables are ignored.
- Output parsing: `<think>` spans (and a leading reasoning block closed by `</think>`) and one Markdown
  fence are removed; the rest must be exactly one JSON value: no repair, no substring hunting, no
  `NaN`, no duplicate keys. `finish_reason=length` counts as invalid.

## Step runner

`run_step_outcome(client, step, inputs, *, desk_id, item, images=None, output_model=None, maker=None)`

1. The ladder is checked first: not empty, no repeats, no `embed`/`rerank`, and among `fast` < `build`
   < `deep` it may only go up (no silent downgrade). `check` and `vlm` may appear anywhere.
2. Per alias: call; validate against `step.schema` (JSON Schema 2020-12, even if the server claims
   guided decoding) and, if given, the pydantic `output_model`. Invalid: one more call on the same alias
   with the bad reply and the validator's messages. Still invalid, unavailable after transport retries,
   context too long, or any other non-auth error: next alias, fresh conversation.
3. Ladder exhausted: `NeedsPersonResult` (reason, attempt trail, tokens; no value). `run_step` raises
   `NeedsPerson` with `.outcome` set to that result.

`StepResult.attempts` counts logical attempts; `tokens_in`/`tokens_out` are summed over all attempts.
Inputs are sent as sorted, indented JSON with `ensure_ascii=False` (Decimal and dates as strings).

**Checker family rule.** `run_check_step(..., maker=ModelInfo)`: every alias of the ladder must have a
declared family that is known and different from the maker's, or `CheckerFamilyRefused` is raised before
any call. A reply whose served model turns out to be of the maker's family (or unknown) is discarded and
the ladder moves on. For start-up checks use `assert_checker_config(cfg, maker_aliases, check_ladder)`;
`checker_ladder(cfg, maker_family)` picks the qualifying aliases.

**Reason codes.** Precise L1 codes travel in `Reason.params["l1_code"]` (`url_not_allowed`,
`model_output_invalid`, `model_unavailable`, `model_context_exceeded`, `model_auth_failed`,
`model_error`, `ladder_exhausted`, `checker_same_family`). Until the additive codes proposed in
`office/contracts/CHANGES.md` are accepted, `Reason.code` uses the nearest existing code
(`_INTERIM_CODE` in `client.py`, the one place to change).

## Fake gateway

In-process (tests):

```python
from desk.llm.fake_gateway import FakeGateway

gw = FakeGateway()  # fast=Qwen4-35B-A3B, build=GLM-5.3-Flash,
gw.reply("fast", "{bad json", times=1)  # deep=Kimi-K3.1-Pro, check=Qwen3.8-27B, vlm=Qwen3-VL
gw.reply("fast", {"total": "12"}, think="...")  # <think> span before the JSON
gw.reply("build", status=429, retry_after_s=1, times=2)
gw.reply(None, {"ok": True}, contains="فاکتور")  # match on prompt text; regex=, header=, endpoint=
gw.reply("fast", delay_s=5)  # client times out
gw.reply("fast", context_length_error=True)  # vLLM context error
client = GatewayClient(cfg, transport=gw.transport())
gw.requests  # every request, with headers, body, prompt text, token estimate
gw.pending()  # scripted replies not yet consumed
```

Reply fields: `content` (text, or a dict/list sent as JSON), `think`, `reasoning_content`, `status`,
`error_message`, `error_type`, `retry_after_s`, `context_length_error`, `delay_s`, `finish_reason`,
`served_model`, `usage`. Rules match in order; `times=None` repeats forever. Unmatched requests get HTTP
400 `fake_unscripted` unless a `default` reply is set. Requests above a model's `max_model_len`
(prompt + `max_tokens`) get the context error without consuming a rule. Token counting:
`ceil(ASCII chars / 4) + one per other character`.

As a local HTTP server (Forge's F10 bench, E1):

```
cd office/desk
uv run python -m desk.llm.fake --port 8099                # OpenAI base http://127.0.0.1:8099/v1
uv run python -m desk.llm.fake --port 8099 --script script.json --no-tokenize
```

`script.json` is a `FakeScript`: `{"models": [{"id": "fast", "served_model": "Qwen4-35B-A3B",
"max_model_len": 32768}], "rules": [{"model": "fast", "times": null, "reply": {"content": {"a": 1}}}],
"default": {"content": "..."}, "tokenize": true}`. Port `0` picks a free port; the first stdout line
names the URL. It binds `127.0.0.1` unless `--host` says otherwise.

Routes: `GET /v1/models` (with `max_model_len`), `POST /v1/chat/completions` (with `stream`),
`POST /v1/messages` (Anthropic, text only, with `stream`), `POST /v1/messages/count_tokens`,
`POST /tokenize` and `/v1/tokenize`. Control: `POST /_fake/rules` (append a list), `POST /_fake/reset`,
`PUT /_fake/models`, `POST /_fake/default`, `POST /_fake/tokenize {"enabled": false}`,
`GET /_fake/requests`. Point Forge's OpenAI path at `http://127.0.0.1:8099/v1` and its Anthropic path at
`http://127.0.0.1:8099`.

In Python tests: `with gw.serve() as srv: srv.base_url` (any free port). Binding a local port needs
permission; the server tests skip with the reason where it is refused (e.g. a sandbox).

## Not built here (deferred)

- Anthropic `/v1/messages` tool use and tool results in the fake (text only; Forge tests that need tool
  calls must add it, or script text replies).
- `weights_sha256` in `ModelInfo` (needs a pinned-model registry; the field stays empty).
- Image sizing or tiling for `vlm` (images are sent as given, as data URLs).
- The precise L1 reason codes (proposed in `office/contracts/CHANGES.md`; interim mapping in place).
- Measurements against a real vLLM/LiteLLM: everything here is tested against the fake only.

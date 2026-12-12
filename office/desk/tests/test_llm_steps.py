"""L1: step runner - one retry with the validation error, escalation fast -> build -> person, family rule."""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from typing import Any

import pytest
from llm_helpers import INVOICE_SCHEMA, STEP, arun, make_client, make_config
from pydantic import BaseModel, ConfigDict, field_validator

from desk.interfaces import NeedsPerson, StepSpec
from desk.llm.client import CheckerFamilyRefused, GatewayAuthError
from desk.llm.fake_gateway import FakeGateway, FakeModel
from desk.llm.steps import (
    NeedsPersonResult,
    StepSuccess,
    assert_checker_config,
    checker_ladder,
    render_inputs,
    require_different_family,
    run_check_step,
    run_step,
    run_step_outcome,
    schema_for,
    validate_ladder,
)
from desk.types import ModelAlias, ModelInfo

GOOD = {"total": "48500000", "supplier": "Acme"}
BAD_SCHEMA = {"total": "48,500,000", "supplier": "Acme"}
INPUTS = {"text": "Invoice 123, total 48,500,000 IRR, supplier Acme"}
QWEN_MAKER = ModelInfo(alias=ModelAlias.fast, model="Qwen4-35B-A3B", family="qwen")
GLM_MAKER = ModelInfo(alias=ModelAlias.build, model="GLM-5.3-Flash", family="glm")


def outcome(gw: FakeGateway, step: StepSpec = STEP, inputs: dict[str, Any] = INPUTS, **kw: Any) -> Any:
    cfg_kw = kw.pop("cfg", {})

    async def go() -> Any:
        async with make_client(gw, **cfg_kw) as c:
            return await run_step_outcome(c, step, inputs, desk_id="desk1", item="item9", **kw)

    return arun(go())


def chat_models(gw: FakeGateway) -> list[str | None]:
    return [r.model for r in gw.requests_to("chat")]


# ---------------------------------------------------------------------------
# Happy path, retry, escalation, needs-person
# ---------------------------------------------------------------------------


def test_valid_first_time() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD)
    res = outcome(gw)
    assert isinstance(res, StepSuccess)
    r = res.result
    assert r.output == GOOD
    assert r.attempts == 1
    assert (r.model.alias, r.model.family, r.model.prompt_version) == (
        ModelAlias.fast,
        "qwen",
        "extract_invoice@1",
    )
    assert r.tokens_in > 0 and r.tokens_out > 0
    [req] = gw.requests_to("chat")
    assert req.headers["x-forge-session"] == "desk1:extract_invoice"
    assert req.headers["x-desk-item"] == "item9"
    assert req.body["messages"][0]["content"] == STEP.system


def test_invalid_output_is_retried_once_with_the_validation_error() -> None:
    gw = FakeGateway()
    gw.reply("fast", BAD_SCHEMA)
    gw.reply("fast", GOOD)
    res = outcome(gw)
    assert isinstance(res, StepSuccess)
    assert res.result.attempts == 2
    assert [a.outcome for a in res.attempts] == ["invalid", "ok"]
    assert chat_models(gw) == ["fast", "fast"]
    retry = gw.requests_to("chat")[1].body["messages"]
    assert [m["role"] for m in retry] == ["system", "user", "assistant", "user"]
    assert retry[2]["content"] == '{"total":"48,500,000","supplier":"Acme"}'
    assert "total" in retry[3]["content"] and "does not match" in retry[3]["content"]
    assert res.result.tokens_in == sum(a.tokens_in for a in res.attempts)


def test_second_invalid_escalates_to_build() -> None:
    gw = FakeGateway()
    gw.reply("fast", "not json at all", times=2)
    gw.reply("build", GOOD)
    res = outcome(gw)
    assert isinstance(res, StepSuccess)
    assert chat_models(gw) == ["fast", "fast", "build"]
    assert res.result.model.alias == ModelAlias.build
    assert res.result.model.family == "glm"
    assert res.result.attempts == 3
    # escalation starts a fresh conversation, not the failed one
    assert len(gw.requests_to("chat")[2].body["messages"]) == 2


def test_ladder_exhausted_gives_needs_person_and_no_value() -> None:
    gw = FakeGateway()
    gw.reply(None, BAD_SCHEMA, times=None)
    res = outcome(gw)
    assert isinstance(res, NeedsPersonResult)
    assert res.kind == "needs_person"
    assert not hasattr(res, "output")
    assert chat_models(gw) == ["fast", "fast", "build", "build"]
    assert [a.outcome for a in res.attempts] == ["invalid"] * 4
    assert res.reason.params["l1_code"] == "ladder_exhausted"
    assert res.reason.params["attempts"] == 4
    assert res.tokens_in > 0


def test_run_step_raises_needs_person_with_the_trail() -> None:
    gw = FakeGateway()
    gw.reply(None, "{", times=None)

    async def go() -> None:
        async with make_client(gw) as c:
            await run_step(c, STEP, INPUTS)

    with pytest.raises(NeedsPerson) as e:
        arun(go())
    assert e.value.reason.params["l1_code"] == "ladder_exhausted"
    assert isinstance(e.value.outcome, NeedsPersonResult)  # type: ignore[attr-defined]
    assert len(e.value.outcome.attempts) == 4  # type: ignore[attr-defined]


def test_unavailable_alias_escalates_without_a_validation_retry() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=503, times=None)
    gw.reply("build", GOOD)
    res = outcome(gw, cfg={"max_retries": 1})
    assert isinstance(res, StepSuccess)
    assert chat_models(gw) == ["fast", "fast", "build"]  # two transport tries on fast, then build
    assert [a.outcome for a in res.attempts] == ["unavailable", "ok"]


def test_timeouts_escalate() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, delay_s=1.0, times=None)
    gw.reply("build", GOOD)
    res = outcome(gw, cfg={"timeout_s": 0.05, "max_retries": 0})
    assert isinstance(res, StepSuccess)
    assert res.result.model.alias == ModelAlias.build


def test_context_too_long_escalates_to_a_larger_window() -> None:
    gw = FakeGateway(
        models=[
            FakeModel(id="fast", served_model="Qwen4-35B-A3B", max_model_len=700),
            FakeModel(id="build", served_model="GLM-5.3-Flash", max_model_len=131072),
        ]
    )
    gw.reply("build", GOOD)
    res = outcome(gw, inputs={"text": "ف" * 400})
    assert isinstance(res, StepSuccess)
    assert res.attempts[0].outcome == "context_too_long"
    assert chat_models(gw) == ["build"]  # fast was refused by the pre-flight count


def test_errors_on_every_alias_end_with_a_person() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=400, error_message="bad request", times=None)
    gw.reply("build", status=500, times=None)
    res = outcome(gw, cfg={"max_retries": 0})
    assert isinstance(res, NeedsPersonResult)
    assert [a.outcome for a in res.attempts] == ["error", "unavailable"]


def test_auth_failure_is_raised_not_escalated() -> None:
    gw = FakeGateway()
    gw.reply("fast", status=403)
    with pytest.raises(GatewayAuthError):
        outcome(gw)
    assert chat_models(gw) == ["fast"]


def test_pydantic_model_is_validated_after_the_schema() -> None:
    class Invoice(BaseModel):
        model_config = ConfigDict(extra="forbid")
        total: str
        supplier: str

        @field_validator("total")
        @classmethod
        def positive(cls, v: str) -> str:
            if int(v) <= 0:
                raise ValueError("total must be positive")
            return v

    gw = FakeGateway()
    gw.reply("fast", {"total": "0", "supplier": "Acme"})
    gw.reply("fast", GOOD)
    res = outcome(gw, output_model=Invoice)
    assert isinstance(res, StepSuccess)
    assert "total must be positive" in res.attempts[0].detail


def test_non_object_output_is_wrapped() -> None:
    step = dataclasses.replace(STEP, schema={"type": "array", "items": {"type": "string"}})
    gw = FakeGateway()
    gw.reply("fast", ["a", "ب"])
    res = outcome(gw, step=step)
    assert res.result.output == {"value": ["a", "ب"]}


def test_think_output_passes_through_the_runner() -> None:
    gw = FakeGateway()
    gw.reply("fast", GOOD, think="let me add the lines first")
    assert isinstance(outcome(gw), StepSuccess)


def test_persian_arabic_inputs_and_outputs_round_trip() -> None:
    reply = {"total": "48500000", "supplier": "شرکت بازرگانی افق — شركة الأفق"}
    gw = FakeGateway()
    gw.reply("fast", reply, contains="مبلغ کل: ۴۸٬۵۰۰٬۰۰۰ ریال")
    res = outcome(gw, inputs={"text": "فاکتور ۱۲۳ — مبلغ کل: ۴۸٬۵۰۰٬۰۰۰ ریال", "lang": "fa"})
    assert res.result.output == reply


# ---------------------------------------------------------------------------
# Ladders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ladder",
    [(), ("build", "fast"), ("deep", "build"), ("fast", "fast"), ("embed",), ("fast", "rerank"), ("gpt-4o",)],
)
def test_bad_ladders_are_refused_before_any_call(ladder: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        validate_ladder(ladder)
    gw = FakeGateway()
    with pytest.raises(ValueError):
        outcome(gw, step=dataclasses.replace(STEP, ladder=ladder))
    assert gw.requests == []


@pytest.mark.parametrize(
    "ladder", [("fast",), ("fast", "build"), ("fast", "build", "deep"), ("check", "build"), ("vlm", "build")]
)
def test_good_ladders(ladder: tuple[str, ...]) -> None:
    assert validate_ladder(ladder) == tuple(ModelAlias(a) for a in ladder)


# ---------------------------------------------------------------------------
# Checker family rule
# ---------------------------------------------------------------------------


def test_require_different_family() -> None:
    require_different_family("qwen", "glm")
    for maker, checker in [
        ("qwen", "qwen"),
        ("unknown", "glm"),
        ("qwen", None),
        ("qwen", "unknown"),
        ("", "glm"),
    ]:
        with pytest.raises(CheckerFamilyRefused) as e:
            require_different_family(maker, checker)
        assert e.value.reason.params["l1_code"] == "checker_same_family"


def test_checker_ladder_picks_other_families() -> None:
    cfg = make_config()  # fast=qwen, build=glm, deep=kimi, check=qwen
    assert checker_ladder(cfg, "qwen") == (ModelAlias.build, ModelAlias.deep)
    assert checker_ladder(cfg, "glm") == (ModelAlias.check, ModelAlias.deep)
    with pytest.raises(CheckerFamilyRefused):
        checker_ladder(cfg, "qwen", candidates=("check",))
    with pytest.raises(CheckerFamilyRefused):
        checker_ladder(cfg, "unknown")


def test_same_family_configuration_is_refused_at_start_up() -> None:
    cfg = make_config()
    assert_checker_config(cfg, ["build"], ["check"])  # glm maker, qwen checker: fine
    with pytest.raises(CheckerFamilyRefused):
        assert_checker_config(cfg, ["fast"], ["check"])  # both qwen
    with pytest.raises(CheckerFamilyRefused):
        assert_checker_config(make_config(alias_families={"fast": "qwen"}), ["fast"], ["check"])  # unknown


def test_check_step_on_maker_family_never_calls_the_model() -> None:
    step = dataclasses.replace(STEP, name="check_values", ladder=(ModelAlias.check,))
    gw = FakeGateway()
    gw.reply("check", GOOD)

    async def go() -> None:
        async with make_client(gw) as c:
            await run_check_step(c, step, INPUTS, maker=QWEN_MAKER)

    with pytest.raises(CheckerFamilyRefused):
        arun(go())
    assert gw.requests == []


def test_check_step_runs_on_another_family() -> None:
    step = dataclasses.replace(STEP, name="check_values", ladder=(ModelAlias.check,))
    gw = FakeGateway()
    gw.reply("check", GOOD)

    async def go() -> Any:
        async with make_client(gw) as c:
            return await run_check_step(c, step, INPUTS, maker=GLM_MAKER)

    res = arun(go())
    assert isinstance(res, StepSuccess)
    assert res.result.model.family == "qwen"


def test_misrouted_checker_reply_of_maker_family_is_discarded() -> None:
    # Declared glm, but the gateway actually served a Qwen model: the reply must not be used.
    step = dataclasses.replace(STEP, name="check_values", ladder=(ModelAlias.build,))
    gw = FakeGateway()
    gw.reply("build", GOOD, served_model="Qwen3.8-27B")

    async def go() -> Any:
        async with make_client(gw) as c:
            return await run_check_step(c, step, INPUTS, maker=QWEN_MAKER)

    res = arun(go())
    assert isinstance(res, NeedsPersonResult)
    assert res.attempts[0].outcome == "family_refused"
    assert len(gw.requests_to("chat")) == 1  # no validation retry on a refused family


def test_misrouted_checker_moves_up_the_ladder() -> None:
    step = dataclasses.replace(STEP, name="check_values", ladder=(ModelAlias.build, ModelAlias.deep))
    gw = FakeGateway()
    gw.reply("build", GOOD, served_model="qwen-something")
    gw.reply("deep", GOOD)

    async def go() -> Any:
        async with make_client(gw) as c:
            return await run_check_step(c, step, INPUTS, maker=QWEN_MAKER)

    res = arun(go())
    assert isinstance(res, StepSuccess)
    assert res.result.model.family == "kimi"


# ---------------------------------------------------------------------------
# Inputs and schemas
# ---------------------------------------------------------------------------


def test_render_inputs_keeps_script_and_serialises_types() -> None:
    @dataclasses.dataclass
    class Line:
        qty: Decimal

    text = render_inputs(
        {
            "b": Decimal("48500000.50"),
            "a": dt.date(2026, 12, 12),
            "c": "مبلغ ۴۸٬۵۰۰",
            "d": Line(Decimal("2")),
            "e": {1, 2},
        }
    )
    assert text.index('"a"') < text.index('"b"')
    assert '"48500000.50"' in text and '"2026-12-12"' in text and "مبلغ ۴۸٬۵۰۰" in text
    assert '"qty": "2"' in text
    with pytest.raises(TypeError):
        render_inputs({"x": object()})


def test_schema_for_pydantic_model() -> None:
    class Out(BaseModel):
        model_config = ConfigDict(extra="forbid")
        total: str

    s = schema_for(Out)
    assert s["additionalProperties"] is False
    assert s["required"] == ["total"]
    assert INVOICE_SCHEMA["additionalProperties"] is False

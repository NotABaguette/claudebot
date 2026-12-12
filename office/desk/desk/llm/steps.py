"""L1: the one-shot, schema-constrained step runner, and the checker family rule.

``run_step_outcome`` walks the step's ladder. Per alias: call; if the output does not parse or fails
the JSON Schema (and the optional pydantic model), call once more on the same alias with the
validation error; if it still fails, or the alias is unavailable / out of context, go to the next
alias. When the ladder is exhausted the result is a typed ``NeedsPersonResult`` - never a guessed
value. ``run_step`` (the ``ModelClient`` protocol method) raises ``NeedsPerson`` instead.

Output is validated here even when the server claims guided decoding.

Ladders may only go up: ``fast`` < ``build`` < ``deep``; ``check`` and ``vlm`` are pools of their own
and may appear anywhere; ``embed`` and ``rerank`` cannot run a JSON step. There is no silent
downgrade: a ladder that goes down is a configuration error raised before any call.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ValidationError

from desk.interfaces import NeedsPerson, StepResult, StepSpec
from desk.llm.client import (
    CheckerFamilyRefused,
    ContextTooLong,
    GatewayConfig,
    GatewayError,
    GatewayUnavailable,
    check_completion,
    l1_reason,
    parse_json_content,
    user_content,
)
from desk.types import ModelAlias, ModelInfo, Reason

if TYPE_CHECKING:
    from desk.llm.client import GatewayClient

LADDER_RANK: dict[ModelAlias, int] = {ModelAlias.fast: 0, ModelAlias.build: 1, ModelAlias.deep: 2}
NOT_FOR_STEPS = frozenset({ModelAlias.embed, ModelAlias.rerank})
RETRIES_PER_ALIAS = 1  # PLAN L1: one retry with the validation error, then escalate
_MAX_ECHO = 8000  # characters of the invalid reply echoed back in the retry


def validate_ladder(ladder: Sequence[ModelAlias | str]) -> tuple[ModelAlias, ...]:
    """Normalise and check a ladder; ValueError when empty, repeated, downward or using embed/rerank."""
    if not ladder:
        raise ValueError("a step ladder needs at least one alias")
    out = tuple(ModelAlias(a) for a in ladder)
    if len(set(out)) != len(out):
        raise ValueError(f"ladder repeats an alias: {[a.value for a in out]}")
    bad = [a.value for a in out if a in NOT_FOR_STEPS]
    if bad:
        raise ValueError(f"aliases {bad} cannot run a JSON step")
    ranks = [LADDER_RANK[a] for a in out if a in LADDER_RANK]
    if ranks != sorted(ranks):
        raise ValueError(f"ladder goes down ({[a.value for a in out]}): no silent downgrade")
    return out


# ---------------------------------------------------------------------------
# Family rule for checker steps
# ---------------------------------------------------------------------------


def require_different_family(maker_family: str, checker_family: str | None) -> None:
    """Raise CheckerFamilyRefused unless both families are known and differ."""
    if not maker_family or maker_family == "unknown":
        raise CheckerFamilyRefused(
            l1_reason(
                "checker_same_family", "maker family unknown: diversity cannot be shown", maker=maker_family
            )
        )
    if not checker_family or checker_family == "unknown":
        raise CheckerFamilyRefused(
            l1_reason(
                "checker_same_family", "checker family unknown: diversity cannot be shown", maker=maker_family
            )
        )
    if checker_family == maker_family:
        raise CheckerFamilyRefused(
            l1_reason(
                "checker_same_family",
                f"checker would run on the maker's family {maker_family!r}",
                maker=maker_family,
                checker=checker_family,
            )
        )


def checker_ladder(
    config: GatewayConfig,
    maker_family: str,
    candidates: Iterable[ModelAlias | str] = (ModelAlias.check, ModelAlias.build, ModelAlias.deep),
) -> tuple[ModelAlias, ...]:
    """The candidate aliases whose declared family is known and differs from the maker's, in order.
    Raises CheckerFamilyRefused when none qualifies (refuse at start-up, not at run time)."""
    picked = tuple(
        ModelAlias(a)
        for a in candidates
        if (fam := config.declared_family(a)) and fam != "unknown" and fam != maker_family
    )
    if not picked or maker_family in ("", "unknown"):
        raise CheckerFamilyRefused(
            l1_reason(
                "checker_same_family",
                f"no checker alias of a family other than {maker_family!r}",
                maker=maker_family,
            )
        )
    return picked


def assert_checker_config(
    config: GatewayConfig, maker_aliases: Iterable[ModelAlias | str], check_ladder: Sequence[ModelAlias | str]
) -> None:
    """Start-up check: every alias of the check ladder must have a declared family different from every
    maker alias's declared family. Raises CheckerFamilyRefused on the first conflict."""
    validate_ladder(check_ladder)
    for maker in maker_aliases:
        mf = config.declared_family(maker) or "unknown"
        for checker in check_ladder:
            require_different_family(mf, config.declared_family(checker))


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

AttemptOutcome = Literal["ok", "invalid", "unavailable", "context_too_long", "family_refused", "error"]


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    """One logical attempt of a step (transport retries inside it are in GatewayClient.records)."""

    alias: ModelAlias
    outcome: AttemptOutcome
    detail: str
    model: ModelInfo | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    latency_s: float = 0.0


@dataclass(frozen=True, slots=True)
class StepSuccess:
    """``StepResult`` plus the attempt trail, for callers that want both."""

    result: StepResult
    attempts: tuple[AttemptRecord, ...]
    kind: Literal["ok"] = "ok"


@dataclass(frozen=True, slots=True)
class NeedsPersonResult:
    """The ladder is exhausted: the item goes to a person. Carries no output value at all."""

    step: str
    reason: Reason
    attempts: tuple[AttemptRecord, ...]
    tokens_in: int
    tokens_out: int
    kind: Literal["needs_person"] = "needs_person"


StepOutcome = StepSuccess | NeedsPersonResult


# ---------------------------------------------------------------------------
# Inputs and schemas
# ---------------------------------------------------------------------------


def _json_default(o: Any) -> Any:
    if isinstance(o, BaseModel):
        return o.model_dump(mode="json")
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, dt.date | dt.datetime | dt.time):
        return o.isoformat()
    if isinstance(o, uuid.UUID):
        return str(o)
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return dataclasses.asdict(o)
    if isinstance(o, set | frozenset | tuple):
        return list(o)
    raise TypeError(f"input of type {type(o).__name__} is not JSON-serialisable")


def render_inputs(inputs: Mapping[str, Any]) -> str:
    """The user message: the inputs as JSON, keys sorted, Persian and Arabic kept as written."""
    return json.dumps(dict(inputs), ensure_ascii=False, sort_keys=True, indent=1, default=_json_default)


def schema_for(model: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema of a pydantic model for use as ``StepSpec.schema`` (give the model extra='forbid')."""
    return model.model_json_schema()


def _retry_message(problems: Sequence[str]) -> str:
    listed = "\n".join(f"- {p}" for p in problems)
    return (
        "Your previous reply was rejected by the validator:\n"
        f"{listed}\n"
        "Reply again with only one JSON value that satisfies the response schema. "
        "Do not add explanations. If a value is not in the input, use the schema's way to say so "
        "rather than inventing one."
    )


# ---------------------------------------------------------------------------
# The runner
# ---------------------------------------------------------------------------


async def run_step_outcome(
    client: GatewayClient,
    step: StepSpec,
    inputs: Mapping[str, Any],
    *,
    desk_id: str | None = None,
    item: str | None = None,
    images: Sequence[bytes] | None = None,
    output_model: type[BaseModel] | None = None,
    maker: ModelInfo | None = None,
    session: str | None = None,
) -> StepOutcome:
    """Run a step; return StepSuccess or NeedsPersonResult (never a guessed value).

    ``maker``: for checker steps, the model that produced the values. Every alias whose declared family
    matches (or is unknown) is refused before any call (CheckerFamilyRefused); a reply whose served
    model turns out to be of the maker's family is discarded and the ladder moves on.
    ``output_model``: optional pydantic model validated after the JSON Schema.
    """
    ladder = validate_ladder(step.ladder)
    if maker is not None:
        for alias in ladder:
            require_different_family(maker.family, client.config.declared_family(alias))

    base = [
        {"role": "system", "content": step.system},
        {"role": "user", "content": user_content(render_inputs(inputs), images)},
    ]
    attempts: list[AttemptRecord] = []
    tin = tout = 0

    for alias in ladder:
        messages = list(base)
        for try_no in range(RETRIES_PER_ALIAS + 1):
            try:
                comp = await client.complete(
                    alias,
                    messages,
                    step.schema,
                    schema_name=step.name,
                    desk_id=desk_id,
                    step=step.name,
                    item=item,
                    session=session,
                    prompt_version=step.prompt_version,
                )
            except ContextTooLong as e:
                attempts.append(AttemptRecord(alias, "context_too_long", e.reason.message))
                break
            except GatewayUnavailable as e:
                attempts.append(AttemptRecord(alias, "unavailable", e.reason.message))
                break
            except GatewayError as e:
                if e.status in (401, 403):
                    raise
                attempts.append(AttemptRecord(alias, "error", e.reason.message))
                break
            tin += comp.tokens_in
            tout += comp.tokens_out

            def record(outcome: AttemptOutcome, detail: str, _c: Any = comp, _a: ModelAlias = alias) -> None:
                attempts.append(
                    AttemptRecord(_a, outcome, detail, _c.model, _c.tokens_in, _c.tokens_out, _c.latency_s)
                )

            if maker is not None and (comp.model.family in ("unknown", maker.family)):
                record("family_refused", f"served model {comp.model.model!r} is family {comp.model.family!r}")
                break

            problems = check_completion(comp, step.schema)
            value: Any = None
            if not problems:
                value = parse_json_content(comp.content)
                if output_model is not None:
                    try:
                        output_model.model_validate(value)
                    except ValidationError as ve:
                        problems = [
                            f"{'/'.join(str(p) for p in err['loc']) or '(root)'}: {err['msg']}"
                            for err in ve.errors()[:8]
                        ]
            if not problems:
                record("ok", "valid")
                if not isinstance(value, Mapping):
                    value = {"value": value}
                result = StepResult(
                    output=value, model=comp.model, tokens_in=tin, tokens_out=tout, attempts=len(attempts)
                )
                return StepSuccess(result=result, attempts=tuple(attempts))

            record("invalid", "; ".join(problems))
            if try_no < RETRIES_PER_ALIAS:
                messages = [
                    *base,
                    {"role": "assistant", "content": comp.content[:_MAX_ECHO]},
                    {"role": "user", "content": _retry_message(problems)},
                ]

    trail = ", ".join(f"{a.alias.value}:{a.outcome}" for a in attempts) or "no attempt"
    reason = l1_reason(
        "ladder_exhausted",
        f"step {step.name!r}: no valid output from ladder {[a.value for a in ladder]} ({trail})",
        step=step.name,
        attempts=len(attempts),
        last_outcome=attempts[-1].outcome if attempts else None,
    )
    return NeedsPersonResult(
        step=step.name, reason=reason, attempts=tuple(attempts), tokens_in=tin, tokens_out=tout
    )


async def run_step(
    client: GatewayClient,
    step: StepSpec,
    inputs: Mapping[str, Any],
    *,
    desk_id: str | None = None,
    item: str | None = None,
    **kwargs: Any,
) -> StepResult:
    """Protocol form: StepResult, or raise NeedsPerson (with ``.outcome`` holding the full trail)."""
    outcome = await run_step_outcome(client, step, inputs, desk_id=desk_id, item=item, **kwargs)
    if isinstance(outcome, NeedsPersonResult):
        exc = NeedsPerson(outcome.reason)
        exc.outcome = outcome  # type: ignore[attr-defined]
        raise exc
    return outcome.result


async def run_check_step(
    client: GatewayClient,
    step: StepSpec,
    inputs: Mapping[str, Any],
    maker: ModelInfo,
    **kwargs: Any,
) -> StepOutcome:
    """A checker step: the family rule is enforced before and after every call."""
    return await run_step_outcome(client, step, inputs, maker=maker, **kwargs)


__all__ = [
    "LADDER_RANK",
    "AttemptRecord",
    "NeedsPersonResult",
    "StepOutcome",
    "StepSuccess",
    "assert_checker_config",
    "checker_ladder",
    "render_inputs",
    "require_different_family",
    "run_check_step",
    "run_step",
    "run_step_outcome",
    "schema_for",
    "validate_ladder",
]

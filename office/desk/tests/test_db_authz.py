# ruff: noqa: E501  (SQL text)
"""S1 authorization inside a desk (migration ``0004_authz``), enforced by PostgreSQL itself.

0003 keeps desks apart; these tests are about what a person may do inside their own desk. Every attack
goes through the real login role ``s1_app`` (in ``desk_app``) with hand-written SQL, i.e. what any bug or
injection in the API could send. The worker role ``s1_worker`` is used where the pipeline is the only
legitimate writer. Synthetic data only."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal

import pytest
from db_seed import SeededDesk, new_suffix, seed_desk

pytest.importorskip("sqlalchemy")
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from desk.store import models as M
from desk.store.queue import PgQueue

FIGURE = Decimal("12500.75")  # seed_desk's amount, also the T3 key figure


@dataclass(frozen=True)
class Desk:
    seed: SeededDesk
    second: str  # second_approver
    approver2: str  # another approver
    member: str  # a plain member (user)
    supervisor: str  # ai_supervisor

    @property
    def d(self) -> str:
        return self.seed.desk


def make_desk(engines, label: str) -> Desk:  # type: ignore[no-untyped-def]
    with engines["owner"].begin() as c:
        s = seed_desk(c, label)
        x = Desk(
            s,
            f"u-second-{s.suffix}",
            f"u-approver2-{s.suffix}",
            f"u-member-{s.suffix}",
            f"u-sup-{s.suffix}",
        )
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES "
                "(:d, 'user', :s, 'second_approver'), (:d, 'user', :a2, 'approver'), "
                "(:d, 'user', :m, 'member'), (:d, 'user', :sup, 'ai_supervisor'), "
                "(:d, 'user', :req, 'member'), (:d, 'user', :ins, 'member')"
            ),
            {
                "d": s.desk,
                "s": x.second,
                "a2": x.approver2,
                "m": x.member,
                "sup": x.supervisor,
                "req": s.requester,
                "ins": s.instructor,
            },
        )
    return x


def new_approval(
    engines,  # type: ignore[no-untyped-def]
    x: Desk,
    *,
    tier: str = "T2",
    required: int = 1,
    second: bool = False,
    figure: bool = False,
    single: bool = False,
) -> tuple[str, str]:
    """A new change set waiting for approval and its open change-approval decision (no approvals yet)."""
    sfx = new_suffix()
    cs, dec = f"cs_n{sfx}", f"dec_n{sfx}"
    with engines["owner"].begin() as c:
        c.execute(
            text(
                "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, on_behalf_of_id, "
                "instructions, tier, document) SELECT :cs, desk_id, 'waiting_approval', 'ردیف', 'invoice_entry', "
                "maker_kind, maker_id, on_behalf_of_id, instructions, :tier, '{}' FROM change_sets WHERE id = :src"
            ),
            {"cs": cs, "tier": tier, "src": x.seed.change_set},
        )
        c.execute(
            text(
                "INSERT INTO decisions (id, desk_id, kind, title, tier, change_set_id, approvals_required, "
                "second_approver_required, requires_typed_figure, key_figure_expected, single_approver_mode) "
                "VALUES (:dec, :d, 'change_approval', '{}', :tier, :cs, :req, :sec, :fig, :amt, :single)"
            ),
            {
                "dec": dec,
                "d": x.d,
                "tier": tier,
                "cs": cs,
                "req": required,
                "sec": second,
                "fig": figure,
                "amt": FIGURE,
                "single": single,
            },
        )
    return cs, dec


def new_decision(engines, x: Desk, kind: str, options: list[str] | None = None) -> str:  # type: ignore[no-untyped-def]
    dec = f"dec_k{new_suffix()}"
    opts = json.dumps([{"id": o, "label": {"key": o, "params": {}}} for o in (options or [])])
    with engines["owner"].begin() as c:
        c.execute(
            text(
                "INSERT INTO decisions (id, desk_id, kind, title, question, options) "
                "VALUES (:id, :d, :k, '{}', 'کدام؟', CAST(:o AS jsonb))"
            ),
            {"id": dec, "d": x.d, "k": kind, "o": opts},
        )
    return dec


def state_of(engines, table: str, key: str) -> str:  # type: ignore[no-untyped-def]
    col = "state" if table == "change_sets" else "status"
    with engines["owner"].connect() as c:
        return c.execute(text(f"SELECT {col} FROM {table} WHERE id = :k"), {"k": key}).scalar_one()


def approve(engines, who: str, dec: str, verdict: str = "approve", figure: Decimal | None = None) -> None:  # type: ignore[no-untyped-def]
    with M.acting_as(engines["app"], who) as c:
        c.execute(text("SELECT decision_approve(:dec, :v, :f)"), {"dec": dec, "v": verdict, "f": figure})


def close(engines, who: str, dec: str) -> str:  # type: ignore[no-untyped-def]
    with M.acting_as(engines["app"], who) as c:
        return c.execute(text("SELECT decision_close_approval(:dec)"), {"dec": dec}).scalar_one()


@pytest.fixture(scope="module")
def desk(engines) -> Desk:  # type: ignore[no-untyped-def]
    return make_desk(engines, "z")


# ---------------------------------------------------------------------------
# Finding 1: decisions cannot be closed or rewritten by a member
# ---------------------------------------------------------------------------

DECISION_TAMPERING = [
    "UPDATE decisions SET status = 'decided', decided_at = now() WHERE id = :dec",
    "UPDATE decisions SET status = 'cancelled', decided_at = now() WHERE id = :dec",
    'UPDATE decisions SET resolution = \'{"outcome": "approved"}\' WHERE id = :dec',
    "UPDATE decisions SET approvals_required = 0 WHERE id = :dec",
    "UPDATE decisions SET second_approver_required = false WHERE id = :dec",
    "UPDATE decisions SET requires_typed_figure = false WHERE id = :dec",
    "UPDATE decisions SET single_approver_mode = true WHERE id = :dec",
    "UPDATE decisions SET tier = 'T0' WHERE id = :dec",
    "UPDATE decisions SET key_figure_expected = 1 WHERE id = :dec",
    "UPDATE decisions SET change_set_id = NULL, kind = 'question' WHERE id = :dec",
    "UPDATE decisions SET escalate_at = NULL, assigned_to = '[]' WHERE id = :dec",
]


@pytest.mark.parametrize("sql", DECISION_TAMPERING)
@pytest.mark.parametrize("who", ["owner", "approver"])
def test_member_cannot_close_or_rewrite_a_decision(engines, desk: Desk, sql: str, who: str) -> None:
    """Finding 1: table-wide UPDATE on decisions let any member resolve it or drop its requirements."""
    person = {"owner": desk.seed.owner, "approver": desk.seed.approver}[who]
    with M.acting_as(engines["app"], person) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text(sql), {"dec": desk.seed.decision})
    assert state_of(engines, "decisions", desk.seed.decision) == "open"


def test_member_may_delegate_an_open_decision(engines, desk: Desk) -> None:
    with M.acting_as(engines["app"], desk.member) as c:
        n = c.execute(
            text("UPDATE decisions SET delegated_to_id = :u, updated_at = now() WHERE id = :dec"),
            {"u": desk.second, "dec": desk.seed.decision},
        ).rowcount
    assert n == 1


def test_decision_guard_refuses_protected_columns_even_with_a_broader_grant(engines, desk: Desk) -> None:
    """Finding 1, second line: if a later grant widened the app's columns, the trigger still refuses."""
    cols = "status, decided_at, approvals_required, resolution"
    with engines["owner"].begin() as c:
        c.execute(text(f"GRANT UPDATE ({cols}) ON decisions TO desk_app"))
    try:
        for sql in (
            "UPDATE decisions SET status = 'decided', decided_at = now() WHERE id = :dec",
            "UPDATE decisions SET approvals_required = 0 WHERE id = :dec",
            "UPDATE decisions SET resolution = '{}' WHERE id = :dec",
        ):
            with (
                M.acting_as(engines["app"], desk.seed.owner) as c,
                pytest.raises(DBAPIError, match="decision"),
            ):
                c.execute(text(sql), {"dec": desk.seed.decision})
    finally:
        with engines["owner"].begin() as c:
            c.execute(text(f"REVOKE UPDATE ({cols}) ON decisions FROM desk_app"))
            c.execute(text("GRANT UPDATE (delegated_to_id, updated_at) ON decisions TO desk_app"))
    assert state_of(engines, "decisions", desk.seed.decision) == "open"


def test_t2_closes_only_with_one_valid_approval_and_approves_the_change_set(engines, desk: Desk) -> None:
    cs, dec = new_approval(engines, desk, tier="T2", required=1)
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, desk.seed.approver, dec)
    approve(engines, desk.seed.approver, dec)
    assert close(engines, desk.member, dec) == "approved"  # any member closes: the authority is the approval
    assert state_of(engines, "decisions", dec) == "decided"
    assert state_of(engines, "change_sets", cs) == "approved"
    with pytest.raises(DBAPIError, match="not open"):
        close(engines, desk.seed.approver, dec)


def test_t3_needs_two_valid_approvals_one_from_a_second_approver_with_the_typed_figure(
    engines, desk: Desk
) -> None:
    def t3() -> tuple[str, str]:
        return new_approval(engines, desk, tier="T3", required=2, second=True, figure=True)

    # Two approvers, right figure, but no second approver.
    cs, dec = t3()
    approve(engines, desk.seed.approver, dec, figure=FIGURE)
    approve(engines, desk.approver2, dec, figure=FIGURE)
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, desk.seed.owner, dec)
    # Second approver typed the wrong figure: only one valid approval.
    cs, dec = t3()
    approve(engines, desk.seed.approver, dec, figure=FIGURE)
    approve(engines, desk.second, dec, figure=FIGURE + 1)
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, desk.seed.owner, dec)
    # One approval only.
    cs, dec = t3()
    approve(engines, desk.second, dec, figure=FIGURE)
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, desk.seed.owner, dec)
    assert state_of(engines, "change_sets", cs) == "waiting_approval"
    # Approver and second approver, both with the right figure.
    cs, dec = t3()
    approve(engines, desk.seed.approver, dec, figure=FIGURE)
    approve(engines, desk.second, dec, figure=FIGURE)
    assert close(engines, desk.seed.owner, dec) == "approved"
    assert state_of(engines, "change_sets", cs) == "approved"


def test_t3_requires_two_approvers_even_if_the_row_says_one(engines, desk: Desk) -> None:
    _cs, dec = new_approval(engines, desk, tier="T3", required=1, figure=True)
    approve(engines, desk.second, dec, figure=FIGURE)
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, desk.seed.owner, dec)


def test_reject_wins_and_leaves_the_change_set_waiting(engines, desk: Desk) -> None:
    cs, dec = new_approval(engines, desk, tier="T2")
    approve(engines, desk.seed.approver, dec)
    approve(engines, desk.second, dec, verdict="reject")
    assert close(engines, desk.seed.owner, dec) == "rejected"
    assert state_of(engines, "change_sets", cs) == "waiting_approval"


def test_resolve_needs_the_role_for_the_kind_and_never_closes_a_change_approval(engines, desk: Desk) -> None:
    resolve = "SELECT decision_resolve(:dec, :o, NULL, 'یادداشت')"
    model = new_decision(engines, desk, "model_confirmation", ["confirm"])
    for person in (desk.member, desk.seed.approver):
        with (
            M.acting_as(engines["app"], person) as c,
            pytest.raises(DBAPIError, match="needs one of the roles"),
        ):
            c.execute(text(resolve), {"dec": model, "o": "confirm"})
    with M.acting_as(engines["app"], desk.seed.owner) as c, pytest.raises(DBAPIError, match="unknown option"):
        c.execute(text(resolve), {"dec": model, "o": "nope"})
    with M.acting_as(engines["app"], desk.seed.owner) as c:
        c.execute(text(resolve), {"dec": model, "o": "confirm"})
    assert state_of(engines, "decisions", model) == "decided"

    question = new_decision(engines, desk, "question")
    with M.acting_as(engines["app"], "u-x", groups=[desk.seed.group]) as c:  # member through a group
        c.execute(text("SELECT decision_resolve(:dec, NULL, 'تامین‌کننده الف')"), {"dec": question})
    with engines["owner"].connect() as c:
        res = c.execute(text("SELECT resolution FROM decisions WHERE id = :d"), {"d": question}).scalar_one()
    assert res["by"] == {"kind": "person", "id": "u-x"} and res["value"] == "تامین‌کننده الف"

    with (
        M.acting_as(engines["app"], desk.seed.owner) as c,
        pytest.raises(DBAPIError, match="change approval"),
    ):
        c.execute(text(resolve), {"dec": desk.seed.decision, "o": None})


def test_only_the_owner_cancels(engines, desk: Desk) -> None:
    dec = new_decision(engines, desk, "filing_ambiguity")
    with M.acting_as(engines["app"], desk.seed.approver) as c, pytest.raises(DBAPIError, match="owner"):
        c.execute(text("SELECT decision_cancel(:dec)"), {"dec": dec})
    with M.acting_as(engines["app"], desk.seed.owner) as c:
        c.execute(text("SELECT decision_cancel(:dec, 'تکراری')"), {"dec": dec})
    assert state_of(engines, "decisions", dec) == "cancelled"


def test_worker_cannot_create_closed_decisions_or_close_change_approvals_directly(
    engines, desk: Desk
) -> None:
    born_closed = (
        "INSERT INTO decisions (id, desk_id, kind, title, status, decided_at, change_set_id) "
        "VALUES (:id, :d, 'change_approval', '{}', 'decided', now(), :cs)"
    )
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="created open"):
        c.execute(text(born_closed), {"id": f"dec_w{new_suffix()}", "d": desk.d, "cs": desk.seed.change_set})
    _cs, dec = new_approval(engines, desk)
    with (
        M.as_service(engines["worker"], desk.d) as c,
        pytest.raises(DBAPIError, match="decision_close_approval"),
    ):
        c.execute(
            text("UPDATE decisions SET status = 'decided', decided_at = now() WHERE id = :d"), {"d": dec}
        )
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="fixed at creation"):
        c.execute(text("UPDATE decisions SET approvals_required = 0 WHERE id = :d"), {"d": dec})
    with M.as_service(engines["worker"], desk.d) as c:  # escalation is the worker's
        assert (
            c.execute(
                text("UPDATE decisions SET escalation_level = 1, escalate_at = now() WHERE id = :d"),
                {"d": dec},
            ).rowcount
            == 1
        )
    # The worker closes it the proper way once a valid approval exists.
    approve(engines, desk.seed.approver, dec)
    with M.as_service(engines["worker"], desk.d) as c:
        assert c.execute(text("SELECT decision_close_approval(:d)"), {"d": dec}).scalar_one() == "approved"


def test_closed_decisions_are_final(engines, desk: Desk) -> None:
    dec = new_decision(engines, desk, "question")
    with M.acting_as(engines["app"], desk.member) as c:
        c.execute(text("SELECT decision_resolve(:dec)"), {"dec": dec})
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="closed and final"):
        c.execute(text("UPDATE decisions SET status = 'open', decided_at = NULL WHERE id = :d"), {"d": dec})
    with M.acting_as(engines["app"], desk.member) as c, pytest.raises(DBAPIError, match="closed and final"):
        c.execute(text("UPDATE decisions SET delegated_to_id = 'u-y' WHERE id = :d"), {"d": dec})


# ---------------------------------------------------------------------------
# Finding 2: change set state and control columns
# ---------------------------------------------------------------------------

CHANGE_SET_TAMPERING = [
    "UPDATE change_sets SET state = 'approved' WHERE id = :cs",
    "UPDATE change_sets SET state = 'applied' WHERE id = :cs",
    "UPDATE change_sets SET tier = 'T0' WHERE id = :cs",
    "UPDATE change_sets SET shadow = true WHERE id = :cs",
    "UPDATE change_sets SET purpose = 'revert' WHERE id = :cs",
    "UPDATE change_sets SET max_amount = 1 WHERE id = :cs",
]


@pytest.mark.parametrize("sql", CHANGE_SET_TAMPERING)
def test_member_cannot_move_or_retier_a_change_set(engines, desk: Desk, sql: str) -> None:
    """Finding 2: change_sets was member-writable, so a member could approve or apply it."""
    with (
        M.acting_as(engines["app"], desk.seed.owner) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(sql), {"cs": desk.seed.change_set})
    assert state_of(engines, "change_sets", desk.seed.change_set) == "waiting_approval"


def test_member_cannot_insert_a_change_set(engines, desk: Desk) -> None:
    sql = (
        "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, document) "
        "VALUES (:id, :d, 'approved', 't', 'invoice_entry', 'person', :u, '{}')"
    )
    with (
        M.acting_as(engines["app"], desk.seed.owner) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(sql), {"id": f"cs_i{new_suffix()}", "d": desk.d, "u": desk.seed.owner})


def test_change_set_guard_refuses_even_with_a_broader_grant(engines, desk: Desk) -> None:
    """Without privilege and policy the update finds no row; with both added by mistake the trigger refuses."""
    with engines["owner"].begin() as c:
        c.execute(text("GRANT UPDATE (state, tier) ON change_sets TO desk_app"))
        c.execute(
            text(
                "CREATE POLICY tmp_widened ON change_sets FOR UPDATE TO desk_app "
                "USING (desk_id IN (SELECT desk_actor_desks()))"
            )
        )
    try:
        for sql in (
            "UPDATE change_sets SET state = 'approved' WHERE id = :cs",
            "UPDATE change_sets SET tier = 'T0' WHERE id = :cs",
        ):
            with (
                M.acting_as(engines["app"], desk.seed.owner) as c,
                pytest.raises(DBAPIError, match="change sets"),
            ):
                c.execute(text(sql), {"cs": desk.seed.change_set})
    finally:
        with engines["owner"].begin() as c:
            c.execute(text("DROP POLICY tmp_widened ON change_sets"))
            c.execute(text("REVOKE UPDATE (state, tier) ON change_sets FROM desk_app"))


def test_transition_graph_and_gates(engines, desk: Desk) -> None:
    sfx = new_suffix()
    cs = f"cs_g{sfx}"
    move = "SELECT change_set_transition(:cs, :to)"
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="starts as draft"):
        c.execute(
            text(
                "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, document) "
                "VALUES (:id, :d, 'approved', 't', 'invoice_entry', 'ai_employee', :e, '{}')"
            ),
            {"id": cs, "d": desk.d, "e": desk.seed.employee},
        )
    with M.as_service(engines["worker"], desk.d) as c:
        c.execute(
            text(
                "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, document) "
                "VALUES (:id, :d, 'draft', 't', 'invoice_entry', 'ai_employee', :e, '{}')"
            ),
            {"id": cs, "d": desk.d, "e": desk.seed.employee},
        )
    for to, err in (("applied", "not an allowed transition"), ("approved", "not an allowed transition")):
        with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match=err):
            c.execute(text(move), {"cs": cs, "to": to})
    with M.as_service(engines["worker"], desk.d) as c:
        c.execute(text(move), {"cs": cs, "to": "validating"})
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="needs a tier"):
        c.execute(text(move), {"cs": cs, "to": "waiting_approval"})
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="only a T0"):
        c.execute(text(move), {"cs": cs, "to": "approved"})
    with (
        M.as_service(engines["worker"], desk.d) as c,
        pytest.raises(DBAPIError, match="change_set_transition"),
    ):
        c.execute(text("UPDATE change_sets SET state = 'waiting_approval' WHERE id = :cs"), {"cs": cs})
    with M.as_service(engines["worker"], desk.d) as c:
        c.execute(text("UPDATE change_sets SET tier = 'T2' WHERE id = :cs"), {"cs": cs})  # still validating
        c.execute(text(move), {"cs": cs, "to": "waiting_approval"})
    with (
        M.as_service(engines["worker"], desk.d) as c,
        pytest.raises(DBAPIError, match=r"tier is fixed|never goes below"),
    ):
        c.execute(text("UPDATE change_sets SET tier = 'T0' WHERE id = :cs"), {"cs": cs})
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="fixed at proposal"):
        c.execute(text("UPDATE change_sets SET shadow = true WHERE id = :cs"), {"cs": cs})
    with (
        M.as_service(engines["worker"], desk.d) as c,
        pytest.raises(DBAPIError, match="decision closed as approved"),
    ):
        c.execute(text(move), {"cs": cs, "to": "approved"})
    # The app has no direct way to call the transition at all.
    with (
        M.acting_as(engines["app"], desk.seed.owner) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(move), {"cs": cs, "to": "approved"})
    # Another desk's worker cannot move it.
    other = make_desk(engines, "zo")
    with M.as_service(engines["worker"], other.d) as c, pytest.raises(DBAPIError, match="unknown change set"):
        c.execute(text(move), {"cs": cs, "to": "rejected_by_checks"})


def test_t0_skips_approval_and_shadow_never_waits(engines, desk: Desk) -> None:
    ins = (
        "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, tier, shadow, document) "
        "VALUES (:id, :d, 'validating', 't', 'filing', 'ai_employee', :e, :tier, :sh, '{}')"
    )
    t0, sh = f"cs_t{new_suffix()}", f"cs_s{new_suffix()}"
    with M.as_service(engines["worker"], desk.d) as c:
        c.execute(text(ins), {"id": t0, "d": desk.d, "e": desk.seed.employee, "tier": "T0", "sh": False})
        c.execute(text(ins), {"id": sh, "d": desk.d, "e": desk.seed.employee, "tier": "T2", "sh": True})
        c.execute(text("SELECT change_set_transition(:cs, 'approved')"), {"cs": t0})
    with M.as_service(engines["worker"], desk.d) as c, pytest.raises(DBAPIError, match="non-shadow"):
        c.execute(text("SELECT change_set_transition(:cs, 'waiting_approval')"), {"cs": sh})
    with M.as_service(engines["worker"], desk.d) as c:
        c.execute(text("SELECT change_set_transition(:cs, 'shadow')"), {"cs": sh})
    assert state_of(engines, "change_sets", t0) == "approved"
    assert state_of(engines, "change_sets", sh) == "shadow"


READ_ONLY_FOR_APP = [
    "files", "file_versions", "workbook_models", "model_versions", "extractions", "extraction_fields",
    "change_sets", "change_ops", "impact_reports", "check_results", "human_changes", "aliases",
    "shadow_comparisons", "eval_examples",
]  # fmt: skip


@pytest.mark.parametrize("table", READ_ONLY_FOR_APP)
def test_pipeline_output_is_read_only_for_people(engines, desk: Desk, table: str) -> None:
    """Finding 2 (review-state tables): any member could forge check results, impact reports, extractions."""
    with (
        M.acting_as(engines["app"], desk.seed.owner) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(f"UPDATE {table} SET desk_id = desk_id WHERE desk_id = :d"), {"d": desk.d})


def test_member_cannot_forge_a_passing_check_result(engines, desk: Desk) -> None:
    sql = (
        "INSERT INTO check_results (id, desk_id, change_set_id, step, ok, result) "
        "VALUES (:id, :d, :cs, 'checker', true, '{}')"
    )
    with M.acting_as(engines["app"], desk.member) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text(sql), {"id": f"chk_f{new_suffix()}", "d": desk.d, "cs": desk.seed.change_set})


def test_role_policies_on_findings_rules_and_staff(engines, desk: Desk) -> None:
    s = desk.seed
    rule = "UPDATE model_rules SET status = 'rejected', reviewed_by_id = :u, reviewed_at = now() WHERE desk_id = :d"
    ruling = "UPDATE findings SET status = 'waived', ruling = '{}' WHERE desk_id = :d AND id = :f"
    stop = "UPDATE employees SET stopped = true WHERE desk_id = :d"
    f = f"fnd_{s.suffix}"
    with M.acting_as(engines["app"], s.approver) as c:
        assert c.execute(text(rule), {"u": s.approver, "d": s.desk}).rowcount == 0
        assert c.execute(text(stop), {"d": s.desk}).rowcount == 0
    with M.acting_as(engines["app"], desk.member) as c:
        assert c.execute(text(ruling), {"d": s.desk, "f": f}).rowcount == 0
    with M.acting_as(engines["app"], s.owner) as c, pytest.raises(DBAPIError, match="row-level security"):
        c.execute(text(rule), {"u": "u-someone-else", "d": s.desk})  # reviews only as themself
    with M.acting_as(engines["app"], s.owner) as c:
        assert c.execute(text(rule), {"u": s.owner, "d": s.desk}).rowcount == 1
        c.rollback()
    with M.acting_as(engines["app"], desk.supervisor) as c:
        assert c.execute(text(stop), {"d": s.desk}).rowcount == 1
        c.rollback()
    with M.acting_as(engines["app"], s.approver) as c:
        assert c.execute(text(ruling), {"d": s.desk, "f": f}).rowcount == 1
        c.rollback()


# ---------------------------------------------------------------------------
# Finding 3: approvals need the approver role
# ---------------------------------------------------------------------------

DIRECT_APPROVE = (
    "INSERT INTO approvals (desk_id, decision_id, change_set_id, approver_id, verdict, maker_id) "
    "VALUES (:d, :dec, :cs, :who, 'approve', 'x')"
)


@pytest.mark.parametrize("who", ["member", "group_member", "owner", "supervisor"])
def test_approval_needs_an_approver_role(engines, desk: Desk, who: str) -> None:
    """Finding 3: any desk member who was not maker, requester or instructor could approve."""
    cs, dec = new_approval(engines, desk)
    person, groups = {
        "member": (desk.member, []),
        "group_member": ("u-grp-" + desk.seed.suffix, [desk.seed.group]),
        "owner": (desk.seed.owner, []),  # not a single-approver decision
        "supervisor": (desk.supervisor, []),
    }[who]
    with (
        M.acting_as(engines["app"], person, groups) as c,
        pytest.raises(DBAPIError, match=r"approver role|row-level security"),
    ):
        c.execute(text(DIRECT_APPROVE), {"d": desk.d, "dec": dec, "cs": cs, "who": person})
    with M.acting_as(engines["app"], person, groups) as c, pytest.raises(DBAPIError, match="approver role"):
        c.execute(text("SELECT decision_approve(:dec, 'approve')"), {"dec": dec})


def test_trigger_refuses_a_non_approver_even_without_row_security(engines, desk: Desk) -> None:
    cs, dec = new_approval(engines, desk)
    with engines["owner"].begin() as c, pytest.raises(DBAPIError, match="approver role"):
        c.execute(text(DIRECT_APPROVE), {"d": desk.d, "dec": dec, "cs": cs, "who": desk.member})


def test_approver_through_a_group_and_owner_in_single_approver_mode(engines, desk: Desk) -> None:
    group = f"/finance/approvers{desk.seed.suffix}"
    with engines["owner"].begin() as c:
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'group', :g, 'approver')"
            ),
            {"d": desk.d, "g": group},
        )
    cs, dec = new_approval(engines, desk)
    with M.acting_as(engines["app"], "u-via-group", [group]) as c:
        c.execute(text(DIRECT_APPROVE), {"d": desk.d, "dec": dec, "cs": cs, "who": "u-via-group"})
        role = c.execute(
            text("SELECT approver_role FROM approvals WHERE decision_id = :d"), {"d": dec}
        ).scalar_one()
    assert role == "approver"
    # Single-approver T3: the owner alone, with the typed figure.
    cs, dec = new_approval(engines, desk, tier="T3", required=1, figure=True, single=True)
    approve(engines, desk.seed.owner, dec, figure=FIGURE)
    assert close(engines, desk.seed.owner, dec) == "approved"


@pytest.mark.parametrize(
    ("col", "val"),
    [("typed_figure_ok", "true"), ("single_approver_mode", "true"), ("approver_role", "'second_approver'")],
)
def test_app_cannot_forge_figure_check_mode_or_role(engines, desk: Desk, col: str, val: str) -> None:
    cs, dec = new_approval(engines, desk, tier="T3", required=2, figure=True)
    sql = (
        f"INSERT INTO approvals (desk_id, decision_id, change_set_id, approver_id, verdict, maker_id, {col}) "
        f"VALUES (:d, :dec, :cs, :who, 'approve', 'x', {val})"
    )
    with (
        M.acting_as(engines["app"], desk.seed.approver) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(sql), {"d": desk.d, "dec": dec, "cs": cs, "who": desk.seed.approver})


def test_approval_cannot_target_another_desks_decision(engines, desk: Desk) -> None:
    other = make_desk(engines, "zx")
    cs_b, dec_b = new_approval(engines, other)
    # Desk id of my desk, decision of the other desk.
    with M.acting_as(engines["app"], desk.seed.approver) as c, pytest.raises(DBAPIError):
        c.execute(text(DIRECT_APPROVE), {"d": desk.d, "dec": dec_b, "cs": cs_b, "who": desk.seed.approver})
    # The other desk's id.
    with M.acting_as(engines["app"], desk.seed.approver) as c, pytest.raises(DBAPIError):
        c.execute(text(DIRECT_APPROVE), {"d": other.d, "dec": dec_b, "cs": cs_b, "who": desk.seed.approver})
    with (
        M.acting_as(engines["app"], desk.seed.approver) as c,
        pytest.raises(DBAPIError, match="unknown decision"),
    ):
        c.execute(text("SELECT decision_approve(:dec, 'approve')"), {"dec": dec_b})
    with (
        M.acting_as(engines["app"], desk.seed.approver) as c,
        pytest.raises(DBAPIError, match="unknown decision"),
    ):
        c.execute(text("SELECT decision_close_approval(:dec)"), {"dec": dec_b})


# ---------------------------------------------------------------------------
# Finding 4: jobs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["change_set.apply", "seed.noop", "maintenance.vacuum"])
def test_app_cannot_enqueue_other_job_kinds(engines, desk: Desk, kind: str) -> None:
    """Finding 4: the app could enqueue any job kind (e.g. apply a change set)."""
    q = PgQueue(engines["app"])
    with M.acting_as(engines["app"], desk.member) as c, pytest.raises(DBAPIError, match="row-level security"):
        q.enqueue(kind, {}, desk.d, conn=c)


def test_app_may_enqueue_person_startable_kinds(engines, desk: Desk) -> None:
    q = PgQueue(engines["app"])
    with M.acting_as(engines["app"], desk.member) as c:
        kinds = c.execute(text("SELECT desk_person_job_kinds()")).scalar_one()
        assert kinds and all(re.fullmatch(r"[a-z][a-z0-9_.]{0,63}", k) for k in kinds)
        for k in kinds:
            assert q.enqueue(k, {"file_id": desk.seed.file}, desk.d, conn=c) is not None


@pytest.mark.parametrize(
    ("cols", "vals"),
    [
        ("state", "'done'"),
        ("attempts", "3"),
        ("max_attempts", "1000"),
        ("claimed_by, lease_until", "'w-forged', now() + interval '1 day'"),
        ("heartbeat_at", "now()"),
        ("last_error", "'x'"),
        ("finished_at", "now()"),
    ],
)
def test_app_cannot_set_worker_columns_on_a_job(engines, desk: Desk, cols: str, vals: str) -> None:
    sql = f"INSERT INTO jobs (desk_id, kind, {cols}) VALUES (:d, 'workbook.onboard', {vals})"
    with M.acting_as(engines["app"], desk.member) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text(sql), {"d": desk.d})


@pytest.mark.parametrize(
    "extra",
    [
        {"priority": 0},  # jumping the queue
        {"run_after": "now() - interval '1 hour'"},  # jumping the queue by age
        {"run_after": "now() + interval '30 days'"},  # parking a job to suppress it
        {"dedupe_key": "change_set.apply:cs_1"},  # squatting another kind's dedupe key
        {"dedupe_key": "workbook.onboard:fil_1"},  # squatting a server key of its own kind
        {"dedupe_key": "workbook.onboard:u-someone-else:fil_1"},  # squatting another person's key
    ],
)
def test_app_job_insert_limits(engines, desk: Desk, extra: dict[str, str]) -> None:
    """Queue pre-emption: run_after is bounded and a person's dedupe keys are '<kind>:<actor>:...'."""
    cols, vals, params = ["desk_id", "kind"], [":d", "'workbook.onboard'"], {"d": desk.d}
    for k, v in extra.items():
        cols.append(k)
        if k == "run_after":
            vals.append(v)
        else:
            vals.append(f":{k}")
            params[k] = v
    sql = f"INSERT INTO jobs ({', '.join(cols)}) VALUES ({', '.join(vals)})"
    with M.acting_as(engines["app"], desk.member) as c, pytest.raises(DBAPIError, match="row-level security"):
        c.execute(text(sql), params)


def test_app_job_within_limits(engines, desk: Desk) -> None:
    with M.acting_as(engines["app"], desk.member) as c:
        c.execute(
            text(
                "INSERT INTO jobs (desk_id, kind, priority, dedupe_key, run_after) "
                "VALUES (:d, 'workbook.onboard', 7, :k, now() + interval '2 hours')"
            ),
            {"d": desk.d, "k": f"workbook.onboard:{desk.member}:{new_suffix()}"},
        )


def test_server_dedupe_key_cannot_be_occupied_by_a_person(engines, desk: Desk) -> None:
    key = f"workbook.onboard:{desk.seed.file}"
    q_app, q_worker = PgQueue(engines["app"]), PgQueue(engines["worker"])
    with M.acting_as(engines["app"], desk.member) as c, pytest.raises(DBAPIError, match="row-level security"):
        q_app.enqueue("workbook.onboard", {}, desk.d, dedupe_key=key, conn=c)
    assert q_worker.enqueue("workbook.onboard", {}, desk.d, dedupe_key=key) is not None


# ---------------------------------------------------------------------------
# Other paths to the same outcomes (re-read of 0003)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM decisions WHERE id = :dec",
        "DELETE FROM change_sets WHERE id = :cs",
        "DELETE FROM jobs WHERE desk_id = :d",
        "INSERT INTO decisions (id, desk_id, kind, title, status, decided_at, change_set_id) VALUES ('dec_reins1', :d, 'change_approval', '{}', 'decided', now(), :cs)",
        "INSERT INTO decisions (id, desk_id, kind, title, change_set_id, approvals_required) VALUES ('dec_reins2', :d, 'change_approval', '{}', :cs, 0)",
    ],
)
def test_no_delete_and_reinsert_of_decisions_or_change_sets(engines, desk: Desk, sql: str) -> None:
    with (
        M.acting_as(engines["app"], desk.seed.owner) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(sql), {"dec": desk.seed.decision, "cs": desk.seed.change_set, "d": desk.d})


def test_member_cannot_grant_themself_a_role(engines, desk: Desk) -> None:
    s = desk.seed
    me = "u-grp-self-" + s.suffix
    for who, groups, sql in (
        (me, [s.group], "UPDATE desk_members SET role = 'approver' WHERE desk_id = :d AND principal_id = :g"),
        (
            me,
            [s.group],
            "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'user', :u, 'approver')",
        ),
        (
            s.approver,
            [],
            "UPDATE desk_members SET role = 'second_approver' WHERE desk_id = :d AND principal_id = :u",
        ),
    ):
        with (
            M.acting_as(engines["app"], who, groups) as c,
            pytest.raises(DBAPIError, match="permission denied"),
        ):
            c.execute(text(sql), {"d": s.desk, "g": s.group, "u": who})
    with M.acting_as(engines["app"], me, [s.group]) as c, pytest.raises(DBAPIError, match="owner"):
        c.execute(text("SELECT desk_grant_role(:d, 'user', :u, 'approver')"), {"d": s.desk, "u": me})


# ---------------------------------------------------------------------------
# Second review: owner self-grant, stale approvals, forged findings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'user', :u, 'approver')",
        "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'group', :g, 'second_approver')",
        "UPDATE desk_members SET role = 'second_approver' WHERE desk_id = :d AND principal_id = :u",
    ],
)
def test_owner_cannot_grant_themself_an_approver_role_by_sql(engines, sql: str) -> None:
    x = make_desk(engines, "og")
    with (
        M.acting_as(engines["app"], x.seed.owner, [f"/own/{x.seed.suffix}"]) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(sql), {"d": x.d, "u": x.seed.owner, "g": f"/own/{x.seed.suffix}"})


def test_grant_role_refuses_self_and_own_groups(engines, desk: Desk) -> None:
    s = desk.seed
    mine = f"/own/{s.suffix}"
    grant = "SELECT desk_grant_role(:d, :k, :p, 'approver')"
    for kind, principal in (("user", s.owner), ("group", mine)):
        with (
            M.acting_as(engines["app"], s.owner, [mine]) as c,
            pytest.raises(DBAPIError, match="themself or to a group"),
        ):
            c.execute(text(grant), {"d": s.desk, "k": kind, "p": principal})
    with M.acting_as(engines["app"], s.owner, [mine]) as c:
        assert c.execute(text(grant), {"d": s.desk, "k": "user", "p": f"u-new-ap-{s.suffix}"}).scalar_one()
        added_by = c.execute(
            text("SELECT added_by_id FROM desk_members WHERE desk_id = :d AND principal_id = :p"),
            {"d": s.desk, "p": f"u-new-ap-{s.suffix}"},
        ).scalar_one()
    assert added_by == s.owner


def test_owner_with_an_approver_role_cannot_approve_outside_single_approver_mode(engines) -> None:
    x = make_desk(engines, "oa")
    with engines["owner"].begin() as c:  # however the extra role got there
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'user', :u, 'second_approver')"
            ),
            {"d": x.d, "u": x.seed.owner},
        )
    _cs, dec = new_approval(engines, x)
    with pytest.raises(DBAPIError, match="approver role"):
        approve(engines, x.seed.owner, dec)
    _cs, dec = new_approval(engines, x, single=True)  # a one-person desk: the owner approves
    approve(engines, x.seed.owner, dec)
    assert close(engines, x.seed.owner, dec) == "approved"


def test_removing_approvers_does_not_make_a_desk_single_approver(engines) -> None:
    x = make_desk(engines, "rm")
    _cs, dec = new_approval(engines, x)
    with M.acting_as(engines["app"], x.seed.owner) as c:
        n = c.execute(
            text("DELETE FROM desk_members WHERE desk_id = :d AND role IN ('approver', 'second_approver')"),
            {"d": x.d},
        ).rowcount
        assert n == 3
    with M.acting_as(engines["app"], x.seed.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text("UPDATE desks SET single_approver = true WHERE id = :d"), {"d": x.d})
    with M.acting_as(engines["app"], x.seed.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text("UPDATE decisions SET single_approver_mode = true WHERE id = :dec"), {"dec": dec})
    with pytest.raises(DBAPIError, match="approver role"):
        approve(engines, x.seed.owner, dec)


def test_removed_or_demoted_approver_no_longer_counts(engines) -> None:
    x = make_desk(engines, "st")
    # Removed: approve, then the owner removes the approver; the approval no longer closes the decision.
    cs, dec = new_approval(engines, x)
    approve(engines, x.seed.approver, dec)
    with M.acting_as(engines["app"], x.seed.owner) as c:
        c.execute(
            text("DELETE FROM desk_members WHERE desk_id = :d AND principal_id = :u"),
            {"d": x.d, "u": x.seed.approver},
        )
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, x.seed.owner, dec)
    assert state_of(engines, "change_sets", cs) == "waiting_approval"
    # Demoted: a second approver whose role becomes plain member.
    cs, dec = new_approval(engines, x)
    approve(engines, x.second, dec)
    with engines["owner"].begin() as c:
        c.execute(
            text("UPDATE desk_members SET role = 'member' WHERE desk_id = :d AND principal_id = :u"),
            {"d": x.d, "u": x.second},
        )
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, x.seed.owner, dec)
    # Through a group: the group loses its approver role.
    group = f"/approvers/{x.seed.suffix}"
    with engines["owner"].begin() as c:
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'group', :g, 'approver')"
            ),
            {"d": x.d, "g": group},
        )
    cs, dec = new_approval(engines, x)
    with M.acting_as(engines["app"], "u-in-group", [group]) as c:
        c.execute(text("SELECT decision_approve(:dec, 'approve')"), {"dec": dec})
    with engines["owner"].begin() as c:
        c.execute(
            text("DELETE FROM desk_members WHERE desk_id = :d AND principal_id = :g"), {"d": x.d, "g": group}
        )
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, x.seed.owner, dec)
    # Made an owner since approving.
    cs, dec = new_approval(engines, x)
    approve(engines, x.approver2, dec)
    with engines["owner"].begin() as c:
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'user', :u, 'owner')"
            ),
            {"d": x.d, "u": x.approver2},
        )
    with pytest.raises(DBAPIError, match="not enough valid approvals"):
        close(engines, x.seed.owner, dec)


@pytest.mark.parametrize(
    ("cols", "vals"),
    [
        ("source", "'rule_exception'"),
        ("source, rule_id, model_version_id", "'rule_exception', 'rul_forged', 'mv_forged'"),
        ("source, check_id, match_rule_id", "'reconciliation', 'chk', 'mr'"),
        ("source", "'ai_employee'"),
    ],
)
def test_person_cannot_forge_a_pipeline_finding(engines, desk: Desk, cols: str, vals: str) -> None:
    """Finding.source has no person value; findings come from the pipeline or AI employees only."""
    sql = (
        f"INSERT INTO findings (id, desk_id, key, severity, title, subject, opened_by_kind, opened_by_id, {cols}) "
        f"VALUES (:id, :d, :k, 'high', '{{}}', '{{}}', 'person', :u, {vals})"
    )
    sfx = new_suffix()
    with M.acting_as(engines["app"], desk.member) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text(sql), {"id": f"fnd_f{sfx}", "d": desk.d, "k": f"f{sfx}", "u": desk.member})


@pytest.mark.parametrize(
    "assignment",
    [
        "single_approver = true",
        "quotas = '{\"files\": 1000000}'",
        "state = 'active'",
        "library_accounts = '{}'",
        "forge_instance_id = NULL",
        "created_by_id = 'u-x'",
    ],
)
def test_owner_cannot_change_server_controlled_desk_columns(engines, desk: Desk, assignment: str) -> None:
    with (
        M.acting_as(engines["app"], desk.seed.owner) as c,
        pytest.raises(DBAPIError, match="permission denied"),
    ):
        c.execute(text(f"UPDATE desks SET {assignment} WHERE id = :d"), {"d": desk.d})


def test_owner_still_edits_desk_name_thresholds_and_settings(engines, desk: Desk) -> None:
    with M.acting_as(engines["app"], desk.seed.owner) as c:
        n = c.execute(
            text(
                "UPDATE desks SET name = 'میز', thresholds = '[]', settings = '{}', updated_at = now() WHERE id = :d"
            ),
            {"d": desk.d},
        ).rowcount
    assert n == 1


def test_seeded_approval_got_its_role_from_direct_membership(engines, desk: Desk) -> None:
    with engines["owner"].connect() as c:
        role = c.execute(
            text("SELECT approver_role FROM approvals WHERE decision_id = :d AND approver_id = :u"),
            {"d": desk.seed.decision, "u": desk.seed.approver},
        ).scalar_one()
    assert role == "approver"


# ---------------------------------------------------------------------------
# Third review (0005_approval_gate): no skipping approval by re-validating and re-tiering
# ---------------------------------------------------------------------------

MOVE = "SELECT change_set_transition(:cs, :to)"


def test_worker_cannot_skip_approval_by_revalidating_and_retiering(engines) -> None:
    x = make_desk(engines, "rg")
    cs, _dec = new_approval(engines, x)  # T2, waiting for approval, decision open
    with M.as_service(engines["worker"], x.d) as c, pytest.raises(DBAPIError, match="closed as partial"):
        c.execute(text(MOVE), {"cs": cs, "to": "validating"})
        c.execute(text("UPDATE change_sets SET tier = 'T0' WHERE id = :cs"), {"cs": cs})
        c.execute(text(MOVE), {"cs": cs, "to": "approved"})
    assert state_of(engines, "change_sets", cs) == "waiting_approval"


def test_partial_approval_revalidates_but_never_reopens_the_t0_shortcut(engines) -> None:
    x = make_desk(engines, "pv")
    cs, dec = new_approval(engines, x)
    approve(engines, x.seed.approver, dec, "partial")
    assert close(engines, x.seed.owner, dec) == "partial"
    with M.as_service(engines["worker"], x.d) as c:  # the legitimate path: narrow, re-validate, wait again
        c.execute(text(MOVE), {"cs": cs, "to": "validating"})
    with M.as_service(engines["worker"], x.d) as c, pytest.raises(DBAPIError, match="never goes below"):
        c.execute(text("UPDATE change_sets SET tier = 'T0' WHERE id = :cs"), {"cs": cs})
    with M.as_service(engines["worker"], x.d) as c, pytest.raises(DBAPIError, match="skips approval"):
        c.execute(text(MOVE), {"cs": cs, "to": "approved"})
    with M.as_service(engines["worker"], x.d) as c:
        c.execute(text(MOVE), {"cs": cs, "to": "waiting_approval"})
    assert state_of(engines, "change_sets", cs) == "waiting_approval"


def test_t0_set_that_went_to_people_never_takes_the_shortcut(engines) -> None:
    x = make_desk(engines, "tp")
    cs, dec = new_approval(engines, x, tier="T0")  # a T0 set someone sent for approval anyway
    approve(engines, x.seed.approver, dec, "partial")
    assert close(engines, x.seed.owner, dec) == "partial"
    with M.as_service(engines["worker"], x.d) as c:
        c.execute(text(MOVE), {"cs": cs, "to": "validating"})
    with M.as_service(engines["worker"], x.d) as c, pytest.raises(DBAPIError, match="sent for approval"):
        c.execute(text(MOVE), {"cs": cs, "to": "approved"})


def test_tier_never_drops_below_its_highest(engines, desk: Desk) -> None:
    cs = f"cs_f{new_suffix()}"
    with M.as_service(engines["worker"], desk.d) as c:
        c.execute(
            text(
                "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, tier, document) "
                "VALUES (:id, :d, 'validating', 't', 'invoice_entry', 'ai_employee', :e, 'T1', '{}')"
            ),
            {"id": cs, "d": desk.d, "e": desk.seed.employee},
        )
        c.execute(text("UPDATE change_sets SET tier = 'T3' WHERE id = :cs"), {"cs": cs})
    for lower in ("'T1'", "'T0'", "NULL"):
        with (
            M.as_service(engines["worker"], desk.d) as c,
            pytest.raises(DBAPIError, match="never goes below"),
        ):
            c.execute(text(f"UPDATE change_sets SET tier = {lower} WHERE id = :cs"), {"cs": cs})
    with M.as_service(engines["worker"], desk.d) as c:  # nor can the floor itself be lowered
        c.execute(text("UPDATE change_sets SET tier_floor = 'T0' WHERE id = :cs"), {"cs": cs})
        floor = c.execute(text("SELECT tier_floor FROM change_sets WHERE id = :cs"), {"cs": cs}).scalar_one()
    assert floor == "T3"


def test_genuine_t0_still_skips_approval(engines, desk: Desk) -> None:
    cs = f"cs_z{new_suffix()}"
    with M.as_service(engines["worker"], desk.d) as c:
        c.execute(
            text(
                "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, tier, document) "
                "VALUES (:id, :d, 'validating', 't', 'filing', 'ai_employee', :e, 'T0', '{}')"
            ),
            {"id": cs, "d": desk.d, "e": desk.seed.employee},
        )
        assert c.execute(text(MOVE), {"cs": cs, "to": "approved"}).scalar_one() == "approved"

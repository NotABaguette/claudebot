# ruff: noqa: E501  (SQL text)
"""S1 tenancy and separation of duties, enforced by PostgreSQL itself.

Everything here goes through the real login roles (``s1_app`` in ``desk_app``, ``s1_worker`` in
``desk_worker``) with hand-written SQL, i.e. what any bug or injection in the service could send."""

from __future__ import annotations

from decimal import Decimal

import pytest
from conftest import S1Db
from db_seed import SeededDesk, seed_desk

pytest.importorskip("sqlalchemy")
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from desk.store import models as M

MEMBER_VISIBLE = [t for t in M.TABLES if t not in M.WORKER_ONLY_TABLES and t != "forge_instances"]


def desk_col(table: str) -> str:
    return "id" if table == "desks" else "desk_id"


@pytest.fixture(scope="module")
def two_desks(engines) -> tuple[SeededDesk, SeededDesk]:
    with engines["owner"].begin() as c:
        return seed_desk(c, "a"), seed_desk(c, "b")


def count(conn, table: str, desk: str) -> int:  # type: ignore[no-untyped-def]
    return conn.execute(
        text(f"SELECT count(*) FROM {table} WHERE {desk_col(table)} = :d"), {"d": desk}
    ).scalar_one()


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table", MEMBER_VISIBLE)
def test_member_of_a_reads_a_and_never_b(engines, two_desks, table: str) -> None:
    a, b = two_desks
    with M.acting_as(engines["app"], a.owner) as c:
        assert count(c, table, a.desk) >= 1
        assert count(c, table, b.desk) == 0
        # No WHERE at all: still only desk A.
        desks = {r[0] for r in c.execute(text(f"SELECT DISTINCT {desk_col(table)} FROM {table}"))}
        assert b.desk not in desks and a.desk in desks


@pytest.mark.parametrize("table", MEMBER_VISIBLE)
def test_no_acting_user_sees_nothing(engines, two_desks, table: str) -> None:
    with engines["app"].begin() as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0


def test_membership_through_a_directory_group(engines, two_desks) -> None:
    a, b = two_desks
    with M.acting_as(engines["app"], "u-somebody-else", groups=[a.group]) as c:
        assert count(c, "change_sets", a.desk) == 1
        assert count(c, "change_sets", b.desk) == 0
    with M.acting_as(engines["app"], "u-somebody-else", groups=["/finance/other"]) as c:
        assert c.execute(text("SELECT count(*) FROM change_sets")).scalar_one() == 0


def test_malformed_group_list_fails_closed(engines, two_desks) -> None:
    a, _ = two_desks
    with engines["app"].begin() as c:
        c.execute(
            text(
                "SELECT set_config('desk.actor_id', 'u-x', true), set_config('desk.actor_groups', :g, true)"
            ),
            {"g": f"not json {a.group}"},
        )
        assert c.execute(text("SELECT count(*) FROM desks")).scalar_one() == 0


def test_identity_lasts_one_transaction(engines, two_desks) -> None:
    a, _ = two_desks
    with engines["app"].connect() as c:
        with c.begin():
            M.set_actor(c, a.owner)
            assert count(c, "desks", a.desk) == 1
        with c.begin():  # same pooled connection, next transaction: nobody
            assert c.execute(text("SELECT count(*) FROM desks")).scalar_one() == 0


def test_forge_registry_shows_only_instances_of_my_desks(engines, two_desks) -> None:
    a, b = two_desks
    with M.acting_as(engines["app"], a.owner) as c:
        ids = {r[0] for r in c.execute(text("SELECT id FROM forge_instances"))}
    assert ids == {f"fgi_{a.suffix}"}
    assert f"fgi_{b.suffix}" not in ids


def test_canaries_and_mutation_runs_are_invisible_to_the_app(engines, two_desks) -> None:
    a, _ = two_desks
    for table in M.WORKER_ONLY_TABLES:
        with (
            M.acting_as(engines["app"], a.owner) as c,
            pytest.raises(ProgrammingError, match="permission denied"),
        ):
            c.execute(text(f"SELECT count(*) FROM {table}"))


def test_expected_key_figure_is_not_readable_by_the_app(engines, two_desks) -> None:
    a, b = two_desks
    with (
        M.acting_as(engines["app"], a.owner) as c,
        pytest.raises(ProgrammingError, match="permission denied"),
    ):
        c.execute(text("SELECT key_figure_expected FROM decisions"))
    with (
        M.acting_as(engines["app"], a.owner) as c,
        pytest.raises(ProgrammingError, match="permission denied"),
    ):
        c.execute(text("SELECT * FROM decisions"))
    with M.acting_as(engines["app"], a.owner) as c:
        f = "SELECT decision_figure_matches(:id, :v)"
        assert c.execute(text(f), {"id": a.decision, "v": Decimal("12500.75")}).scalar() is True
        assert c.execute(text(f), {"id": a.decision, "v": Decimal("12500.70")}).scalar() is False
        assert c.execute(text(f), {"id": b.decision, "v": Decimal("12500.75")}).scalar() is None
        # The ORM model defers the column, so an app-side ORM query works.
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        row = (
            Session(bind=c).execute(select(M.DecisionRow).where(M.DecisionRow.id == a.decision)).scalar_one()
        )
        assert row.amount == Decimal("12500.75")


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table", [t for t in MEMBER_VISIBLE if t not in ("approvals", "jobs")])
def test_member_of_a_cannot_update_b(engines, two_desks, table: str) -> None:
    a, b = two_desks
    col = desk_col(table)
    with M.acting_as(engines["app"], a.owner) as c:
        try:
            res = c.execute(text(f"UPDATE {table} SET {col} = {col} WHERE {col} = :d"), {"d": b.desk})
        except ProgrammingError as e:  # no UPDATE privilege on the desk column at all (0004_authz)
            assert "permission denied" in str(e)
        else:
            assert res.rowcount == 0


def test_member_of_a_cannot_insert_into_b(engines, two_desks) -> None:
    a, b = two_desks
    # desk_folders: one of the few tables the app still inserts into (owners; 0004_authz).
    sql = (
        "INSERT INTO desk_folders (id, desk_id, path, nc_file_id, access, kind, attached_by_kind, attached_by_id) "
        "VALUES (:id, :d, :p, :n, 'read', 'attached', 'person', :u)"
    )
    with (
        M.acting_as(engines["app"], a.owner) as c,
        pytest.raises(ProgrammingError, match="row-level security"),
    ):
        c.execute(text(sql), {"id": f"fld_x{a.suffix}", "d": b.desk, "p": "X", "n": 7002, "u": a.owner})
    # Its own desk is fine, and moving that row into desk B is refused (rolled back: the fixture is shared).
    with M.acting_as(engines["app"], a.owner) as c:
        c.execute(text(sql), {"id": f"fld_ok{a.suffix}", "d": a.desk, "p": "Ok", "n": 7001, "u": a.owner})
        with pytest.raises(DBAPIError), c.begin_nested():
            c.execute(
                text("UPDATE desk_folders SET desk_id = :b WHERE id = :id"),
                {"b": b.desk, "id": f"fld_ok{a.suffix}"},
            )
        c.rollback()


def test_member_of_a_cannot_delete_in_b(engines, two_desks) -> None:
    a, b = two_desks
    with M.acting_as(engines["app"], a.owner) as c:
        assert c.execute(text("DELETE FROM desk_members WHERE desk_id = :d"), {"d": b.desk}).rowcount == 0
        assert c.execute(text("DELETE FROM desk_folders WHERE desk_id = :d"), {"d": b.desk}).rowcount == 0
    with engines["owner"].connect() as c:
        assert count(c, "desk_members", b.desk) == 3


def test_app_cannot_delete_pipeline_records(engines, two_desks) -> None:
    a, _ = two_desks
    with (
        M.acting_as(engines["app"], a.owner) as c,
        pytest.raises(ProgrammingError, match="permission denied"),
    ):
        c.execute(text("DELETE FROM change_sets WHERE desk_id = :d"), {"d": a.desk})


def test_only_owners_change_roles(engines, two_desks) -> None:
    a, b = two_desks
    grant = "SELECT desk_grant_role(:d, 'user', :u, 'approver')"  # the only way to add a role (0004_authz)
    with M.acting_as(engines["app"], a.approver) as c, pytest.raises(ProgrammingError, match="owner"):
        c.execute(text(grant), {"d": a.desk, "u": "u-new"})
    with M.acting_as(engines["app"], a.owner) as c, pytest.raises(ProgrammingError, match="owner"):
        c.execute(text(grant), {"d": b.desk, "u": "u-new"})
    with M.acting_as(engines["app"], a.owner) as c:
        assert c.execute(text(grant), {"d": a.desk, "u": f"u-new-{a.suffix}"}).scalar_one() is True
        assert (
            c.execute(text("UPDATE desks SET name = 'میز تازه' WHERE id = :d"), {"d": a.desk}).rowcount == 1
        )
    with M.acting_as(engines["app"], a.approver) as c:
        assert c.execute(text("UPDATE desks SET name = 'x' WHERE id = :d"), {"d": a.desk}).rowcount == 0


def test_only_owners_change_folders_and_autonomy(engines, two_desks) -> None:
    a, _ = two_desks
    promote = "UPDATE autonomy_levels SET level = 'auto' WHERE desk_id = :d"
    detach = "DELETE FROM desk_folders WHERE desk_id = :d AND id = :f"
    with M.acting_as(engines["app"], a.approver) as c:
        assert c.execute(text(promote), {"d": a.desk}).rowcount == 0
        assert c.execute(text(detach), {"d": a.desk, "f": f"fld_{a.suffix}"}).rowcount == 0
        assert (
            c.execute(text("SELECT count(*) FROM desk_folders WHERE desk_id = :d"), {"d": a.desk}).scalar()
            == 1
        )
    with M.acting_as(engines["app"], a.owner) as c:
        assert c.execute(text(promote), {"d": a.desk}).rowcount == 1
        c.rollback()


def test_anyone_signed_in_creates_a_desk_and_owns_it(engines) -> None:
    from db_seed import new_suffix

    desk = f"dsk_new{new_suffix()}"
    with M.acting_as(engines["app"], "u-creator") as c:
        assert c.execute(text("SELECT desk_create(:d, 'میز نو')"), {"d": desk}).scalar() == desk
        role = c.execute(text("SELECT role FROM desk_members WHERE desk_id = :d"), {"d": desk}).scalar()
        assert role == "owner"
    with M.acting_as(engines["app"], "u-stranger") as c:
        assert count(c, "desks", desk) == 0
    with engines["app"].begin() as c, pytest.raises(DBAPIError, match="acting user"):
        c.execute(text("SELECT desk_create(:d, 'x')"), {"d": f"dsk_n{new_suffix()}"})
    with (
        M.acting_as(engines["app"], "u-creator") as c,
        pytest.raises(ProgrammingError, match="permission denied"),
    ):
        c.execute(
            text("INSERT INTO desks (id, name, state, created_by_id) VALUES ('dsk_raw1', 'x', 'active', 'u')")
        )


# ---------------------------------------------------------------------------
# The app role cannot get around row security
# ---------------------------------------------------------------------------


def test_roles_have_no_bypass(engines) -> None:
    with engines["owner"].connect() as c:
        rows = c.execute(
            text(
                "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole FROM pg_roles "
                "WHERE rolname IN ('desk_app', 'desk_worker', 's1_app', 's1_worker')"
            )
        ).all()
    assert len(rows) == 4
    for name, sup, bypass, createrole in rows:
        assert not (sup or bypass or createrole), name


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE change_sets DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE change_sets NO FORCE ROW LEVEL SECURITY",
        "DROP POLICY change_sets_app_select ON change_sets",
        "CREATE POLICY sneak ON change_sets FOR SELECT TO desk_app USING (true)",
        "SET ROLE postgres",
        "SET ROLE desk_worker",
        "SET SESSION AUTHORIZATION postgres",
        "ALTER ROLE s1_app BYPASSRLS",
        "GRANT desk_worker TO s1_app",
        "ALTER TABLE approvals DISABLE TRIGGER USER",
        "CREATE OR REPLACE FUNCTION desk_actor_desks() RETURNS SETOF text LANGUAGE sql AS $$ SELECT id FROM desks $$",
    ],
)
def test_app_cannot_switch_security_off(engines, sql: str) -> None:
    with engines["app"].begin() as c, pytest.raises(DBAPIError):
        c.execute(text(sql))


def test_row_security_off_refuses_instead_of_leaking(engines, two_desks) -> None:
    a, _ = two_desks
    with M.acting_as(engines["app"], a.owner) as c:
        c.execute(text("SET LOCAL row_security = off"))
        with pytest.raises(DBAPIError, match="row-level security"):
            c.execute(text("SELECT count(*) FROM change_sets"))


def test_temp_table_shadowing_does_not_reach_policies(engines, two_desks) -> None:
    """A temporary desk_members cannot stand in for the real one inside the SECURITY DEFINER lookup."""
    a, b = two_desks
    with M.acting_as(engines["app"], a.owner) as c:
        c.execute(
            text(
                "CREATE TEMP TABLE desk_members (desk_id text, principal_kind text, principal_id text, role text)"
            )
        )
        c.execute(
            text("INSERT INTO pg_temp.desk_members VALUES (:d, 'user', :u, 'owner')"),
            {"d": b.desk, "u": a.owner},
        )
        c.execute(text("SET LOCAL search_path = pg_temp, public"))
        assert (
            c.execute(
                text("SELECT count(*) FROM public.change_sets WHERE desk_id = :d"), {"d": b.desk}
            ).scalar()
            == 0
        )


# ---------------------------------------------------------------------------
# Worker role
# ---------------------------------------------------------------------------


def test_worker_sees_only_the_desk_it_serves(engines, two_desks) -> None:
    a, b = two_desks
    with M.as_service(engines["worker"], a.desk) as c:
        for table in M.TABLES:
            if table in ("forge_instances", "jobs"):
                continue
            assert count(c, table, b.desk) == 0, table
        assert count(c, "change_sets", a.desk) == 1
        assert count(c, "canaries", a.desk) == 1
    with engines["worker"].begin() as c:
        assert c.execute(text("SELECT count(*) FROM change_sets")).scalar_one() == 0
        assert (
            c.execute(
                text("SELECT count(*) FROM jobs WHERE desk_id IN (:a, :b)"), {"a": a.desk, "b": b.desk}
            ).scalar()
            == 2
        )
    with (
        M.as_service(engines["worker"], a.desk) as c,
        pytest.raises(ProgrammingError, match="row-level security"),
    ):
        c.execute(
            text(
                "INSERT INTO aliases (desk_id, kind, match_key, as_written, canonical, source) "
                "VALUES (:d, 's', 'k', 'x', 'y', 'import')"
            ),
            {"d": b.desk},
        )


def test_identity_helpers_validate_input(engines) -> None:
    with engines["app"].begin() as c:
        for bad in ("", "a‮b", "x\ny", "z" * 257):
            with pytest.raises(M.IdentityError):
                M.set_actor(c, bad)
        with pytest.raises(M.IdentityError):
            M.set_actor(c, "u", groups=["g\x00"])
        with pytest.raises(M.IdentityError):
            M.set_service_desk(c, "cs_1")


# ---------------------------------------------------------------------------
# Separation of duties
# ---------------------------------------------------------------------------


def _open_decision(engines, label: str) -> SeededDesk:  # type: ignore[no-untyped-def]
    with engines["owner"].begin() as c:
        d = seed_desk(c, label)
        # seed_desk already recorded one approval by d.approver; give the desk a second approver.
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) "
                "VALUES (:d, 'user', :u, 'second_approver'), (:d, 'user', :r, 'member'), (:d, 'user', :i, 'member')"
            ),
            {"d": d.desk, "u": f"u-second-{d.suffix}", "r": d.requester, "i": d.instructor},
        )
    return d


APPROVE = (
    "INSERT INTO approvals (desk_id, decision_id, change_set_id, approver_id, verdict, maker_id) "
    "VALUES (:d, :dec, :cs, :who, 'approve', 'nobody')"
)


def _approve(conn, d: SeededDesk, who: str) -> None:  # type: ignore[no-untyped-def]
    conn.execute(text(APPROVE), {"d": d.desk, "dec": d.decision, "cs": d.change_set, "who": who})


@pytest.mark.parametrize("who", ["maker", "requester", "instructor"])
def test_maker_on_behalf_of_and_instruction_givers_cannot_approve(engines, who: str) -> None:
    d = _open_decision(engines, "sod")
    person = {"maker": d.employee, "requester": d.requester, "instructor": d.instructor}[who]
    with (
        M.acting_as(engines["app"], person) as c,
        pytest.raises(IntegrityError, match="separation of duties"),
    ):
        _approve(c, d, person)
    # Not even the superuser, bypassing row security, can record it.
    with engines["owner"].begin() as c, pytest.raises(IntegrityError, match="separation of duties"):
        _approve(c, d, person)


def test_eligible_approver_approves_as_themself_only(engines) -> None:
    d = _open_decision(engines, "ok")
    second = f"u-second-{d.suffix}"
    with M.acting_as(engines["app"], second) as c:
        _approve(c, d, second)
        row = c.execute(
            text("SELECT maker_id, on_behalf_of_id, instruction_by FROM approvals WHERE approver_id = :u"),
            {"u": second},
        ).one()
    assert row == (d.employee, d.requester, [d.instructor])  # copied from the change set, not 'nobody'
    # An approval in someone else's name is refused (identity comes from the session).
    with (
        M.acting_as(engines["app"], d.owner) as c,
        pytest.raises(ProgrammingError, match=r"row-level security|acting user"),
    ):
        _approve(c, d, f"u-third-{d.suffix}")
    # The same person cannot approve twice.
    with M.acting_as(engines["app"], second) as c, pytest.raises(IntegrityError, match="uq_approvals"):
        _approve(c, d, second)


def test_check_constraint_backs_up_the_trigger(engines) -> None:
    d = _open_decision(engines, "ck")
    # DDL is transactional: the trigger is off only inside this transaction, which is rolled back.
    with engines["owner"].connect() as c:
        c.execute(text("ALTER TABLE approvals DISABLE TRIGGER approvals_enforce"))
        with pytest.raises(IntegrityError, match="separation_of_duties"):
            c.execute(
                text(
                    "INSERT INTO approvals (desk_id, decision_id, change_set_id, approver_id, verdict, "
                    "maker_id, on_behalf_of_id, instruction_by) VALUES (:d, :dec, :cs, :r, 'approve', :m, :r, '[]')"
                ),
                {"d": d.desk, "dec": d.decision, "cs": d.change_set, "r": d.requester, "m": d.employee},
            )
        c.rollback()


def test_approvals_are_insert_only(engines) -> None:
    d = _open_decision(engines, "imm")
    for sql in (
        "UPDATE approvals SET verdict = 'reject' WHERE decision_id = :dec",
        "DELETE FROM approvals WHERE decision_id = :dec",
    ):
        with engines["owner"].begin() as c, pytest.raises(DBAPIError, match="insert-only"):
            c.execute(text(sql), {"dec": d.decision})
    with engines["owner"].begin() as c, pytest.raises(DBAPIError, match="insert-only"):
        c.execute(text("TRUNCATE approvals CASCADE"))


def test_closed_or_non_approval_decisions_take_no_approvals(engines) -> None:
    d = _open_decision(engines, "cl")
    with engines["owner"].begin() as c:
        c.execute(
            text("UPDATE decisions SET status = 'decided', decided_at = now() WHERE id = :id"),
            {"id": d.decision},
        )
    with engines["owner"].begin() as c, pytest.raises(IntegrityError, match="not open"):
        _approve(c, d, f"u-second-{d.suffix}")


def test_change_set_identity_is_frozen(engines) -> None:
    d = _open_decision(engines, "frz")
    for col, val in (("maker_id", "emp_other"), ("on_behalf_of_id", "u-else"), ("instructions", "[]")):
        with engines["owner"].begin() as c, pytest.raises(IntegrityError, match="fixed at proposal"):
            c.execute(
                text(f"UPDATE change_sets SET {col} = :v WHERE id = :id"), {"v": val, "id": d.change_set}
            )
    with engines["owner"].begin() as c:  # other columns still move
        c.execute(text("UPDATE change_sets SET state = 'approved' WHERE id = :id"), {"id": d.change_set})


def test_s1_db_fixture_is_at_head(s1_db: S1Db, engines) -> None:
    with engines["owner"].connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0005_approval_gate"

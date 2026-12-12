# ruff: noqa: E501  (SQL text)
"""S1 schema: migrations apply and roll back, the migrated schema equals the models, the S3 audit chain
lives under the migration system unchanged, and the schema-wide conventions hold (desk id and row-level
security on every table, contract id prefixes, money as NUMERIC, times with time zone)."""

from __future__ import annotations

import hashlib
import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest
from conftest import S1Db, downgrade, migrate

sa = pytest.importorskip("sqlalchemy")
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from desk.store import models as M  # noqa: E402

DESK_DIR = Path(__file__).resolve().parents[1]


def _tables(conn) -> set[str]:  # type: ignore[no-untyped-def]
    rows = conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return {r[0] for r in rows}


def _functions(conn) -> set[str]:  # type: ignore[no-untyped-def]
    rows = conn.execute(
        text(
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public'"
        )
    )
    return {r[0] for r in rows}


# ---------------------------------------------------------------------------
# Static checks (no database)
# ---------------------------------------------------------------------------


def test_models_declare_exactly_the_plan_tables() -> None:
    assert set(M.Base.metadata.tables) == set(M.ALL_TABLES)
    assert len(M.TABLES) == 27
    assert len(M.S4_TABLES) == len(set(M.S4_TABLES)) == 18
    assert not set(M.TABLES) & set(M.S4_TABLES)


def test_every_table_has_a_desk_id_except_documented_exceptions() -> None:
    for name, table in M.Base.metadata.tables.items():
        if name in M.TENANT_EXCEPTIONS:
            continue
        col = table.c.get("desk_id")
        assert col is not None, name
        assert not col.nullable, name
        assert any(fk.column.table.name == "desks" for fk in col.foreign_keys), name
    assert M.Base.metadata.tables["jobs"].c.desk_id.nullable  # interfaces.Job.desk_id is optional


def test_no_float_columns_and_all_times_have_a_zone() -> None:
    for table in M.Base.metadata.tables.values():
        for col in table.columns:
            assert not isinstance(col.type, sa.Float), f"{table.name}.{col.name} is a float"
            if isinstance(col.type, sa.DateTime):
                assert col.type.timezone, f"{table.name}.{col.name} has no time zone"


def test_contract_domains_come_from_desk_types() -> None:
    from desk import types as T

    assert set(M.CHANGE_SET_STATES) == {s.value for s in T.ChangeSetState}
    assert set(M.DECISION_STATUSES) == {"open", "decided", "cancelled"}
    assert set(M.FOLDER_ACCESS) == {"read", "write"}
    assert "approval_uncorrected" in M.EVAL_SOURCES


def test_s3_audit_ddl_is_pinned_by_revision_0001() -> None:
    spec = importlib.util.spec_from_file_location(
        "rev0001", DESK_DIR / "migrations" / "versions" / "0001_roles_and_audit_chain.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ddl = (DESK_DIR / "migrations" / "s3_audit_chain.sql").read_bytes()
    assert hashlib.sha256(ddl).hexdigest() == mod.S3_DDL_SHA256


# ---------------------------------------------------------------------------
# Migrations
# ---------------------------------------------------------------------------


def test_migrations_apply_roll_back_and_reapply(fresh_db: S1Db) -> None:
    engine = create_engine(fresh_db.url())
    try:
        migrate(fresh_db, "head")
        with engine.connect() as c:
            tables = _tables(c)
            assert set(M.ALL_TABLES) | {"audit_chain", "alembic_version"} == tables
            assert {"desk_actor_desks", "approvals_enforce", "audit_chain_check_link"} <= _functions(c)
            assert c.execute(text("SELECT count(*) FROM pg_policies")).scalar_one() > 50

        downgrade(fresh_db, "0005_approval_gate")  # S4 tables, policies and function gone; roles kept
        with engine.connect() as c:
            assert set(M.TABLES) | {"audit_chain", "alembic_version"} == _tables(c)
            assert "employee_token_resolve" not in _functions(c)
            src = c.execute(
                text("SELECT prosrc FROM pg_proc WHERE proname = 'desk_caller_kind'")
            ).scalar_one()
            assert "desk_identity" not in src
            assert not c.execute(
                text("SELECT count(*) FROM pg_policies WHERE policyname = 'jobs_ops_select'")
            ).scalar_one()
            assert not c.execute(
                text("SELECT has_any_column_privilege('desk_ops', 'jobs', 'SELECT')")
            ).scalar_one()
            assert {r[0] for r in c.execute(text("SELECT rolname FROM pg_roles"))} >= set(M.S4_ROLES)

        downgrade(fresh_db, "0004_authz")  # 0005's column gone, 0004's transition and guard back
        with engine.connect() as c:
            cols = {
                r[0]
                for r in c.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns WHERE table_name = 'change_sets'"
                    )
                )
            }
            assert "tier_floor" not in cols
            src = c.execute(
                text("SELECT prosrc FROM pg_proc WHERE proname = 'change_set_transition'")
            ).scalar_one()
            assert "tier_floor" not in src and "closed as partial" not in src

        downgrade(fresh_db, "0003_rls")  # 0004's functions, triggers and column gone; 0003 privileges back
        with engine.connect() as c:
            fns = _functions(c)
            assert "desk_actor_desks" in fns and "approvals_enforce" in fns
            assert not {"decision_close_approval", "change_set_transition", "desk_caller_kind"} & fns
            cols = {
                r[0]
                for r in c.execute(
                    text("SELECT column_name FROM information_schema.columns WHERE table_name = 'approvals'")
                )
            }
            assert not {"approver_role", "approver_group"} & cols
            assert "desk_grant_role" not in fns
            assert c.execute(
                text("SELECT has_table_privilege('desk_app', 'desk_members', 'INSERT')")
            ).scalar_one()
            assert c.execute(
                text("SELECT has_table_privilege('desk_app', 'findings', 'INSERT')")
            ).scalar_one()
            pol = {
                r[0]
                for r in c.execute(
                    text("SELECT policyname FROM pg_policies WHERE tablename = 'desk_members'")
                )
            }
            assert {"desk_members_app_insert", "desk_members_app_update"} <= pol
            trig = {r[0] for r in c.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))}
            assert "decisions_guard" not in trig and "change_sets_guard" not in trig
            assert c.execute(
                text("SELECT has_table_privilege('desk_app', 'change_sets', 'UPDATE')")
            ).scalar_one()
            assert c.execute(text("SELECT has_table_privilege('desk_app', 'jobs', 'INSERT')")).scalar_one()

        downgrade(fresh_db, "0002_core_schema")  # row security off, functions gone, tables kept
        with engine.connect() as c:
            assert c.execute(text("SELECT count(*) FROM pg_policies")).scalar_one() == 0
            assert "desk_actor_desks" not in _functions(c)
            assert set(M.TABLES) <= _tables(c)
            rls = c.execute(text("SELECT count(*) FROM pg_class WHERE relrowsecurity")).scalar_one()
            assert rls == 0

        downgrade(fresh_db, "0001_roles_and_audit_chain")
        with engine.connect() as c:
            assert _tables(c) == {"audit_chain", "alembic_version"}

        downgrade(fresh_db, "base")
        with engine.connect() as c:
            assert _tables(c) == {"alembic_version"}
            assert _functions(c) == set()
            assert c.execute(text("SELECT count(*) FROM alembic_version")).scalar_one() == 0

        migrate(fresh_db, "head")  # roles already exist on the cluster: still applies
        with engine.connect() as c:
            assert (
                c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0006_one_package"
            )
            assert {"decision_close_approval", "change_set_transition", "desk_grant_role"} <= _functions(c)
            assert not c.execute(
                text("SELECT has_table_privilege('desk_app', 'desk_members', 'INSERT')")
            ).scalar_one()
            assert not c.execute(
                text("SELECT has_table_privilege('desk_app', 'change_sets', 'UPDATE')")
            ).scalar_one()
    finally:
        engine.dispose()


def test_migrated_schema_matches_models(s1_db: S1Db) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    engine = create_engine(s1_db.url())
    try:
        with engine.connect() as c:
            ctx = MigrationContext.configure(c, opts={"include_object": M.alembic_include_object})
            diff = compare_metadata(ctx, M.Base.metadata)
        assert diff == []
    finally:
        engine.dispose()


def test_migrated_check_constraints_match_models(engines) -> None:
    """Alembic does not compare CHECK constraints; compare their names and normalised text here."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CheckConstraint as CC

    with engines["owner"].connect() as c:
        live = {
            (r[0], r[1]): r[2]
            for r in c.execute(
                text(
                    "SELECT t.relname, k.conname, pg_get_constraintdef(k.oid) FROM pg_constraint k "
                    "JOIN pg_class t ON t.oid = k.conrelid WHERE k.contype = 'c' AND t.relname = ANY(:t)"
                ),
                {"t": list(M.ALL_TABLES)},
            )
        }
        declared: dict[tuple[str, str], str] = {}
        for table in M.Base.metadata.tables.values():
            for con in table.constraints:
                if isinstance(con, CC):
                    sql = str(con.sqltext.compile(dialect=postgresql.dialect()))
                    declared[(table.name, str(con.name))] = sql
        assert set(live) == set(declared)
        # PostgreSQL normalises the text, so ask it for the canonical form of each declared expression.
        for (table, name), sql in declared.items():
            c.execute(text(f"CREATE TEMP TABLE _ck (LIKE {table}) ON COMMIT DROP"))
            c.execute(text(f"ALTER TABLE _ck ADD CONSTRAINT _probe CHECK ({sql}) NOT VALID"))
            canon = c.execute(
                text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = '_probe'")
            ).scalar_one()
            assert canon.replace(" NOT VALID", "") == live[(table, name)], (table, name)
            c.rollback()


def test_audit_chain_works_under_the_migrated_roles(s1_db: S1Db) -> None:
    """S3's table, triggers and role arrive through revision 0001 unchanged; the worker role appends."""
    pytest.importorskip("cryptography")
    import psycopg
    from test_audit import ev

    from desk.store.audit import PostgresAuditLog

    log = PostgresAuditLog(s1_db.conninfo("s1_worker"))
    seq = log.append(ev(1))
    assert seq >= 1
    assert log.verify().ok
    with psycopg.connect(s1_db.conninfo("s1_worker")) as c, pytest.raises(psycopg.Error):
        c.execute("UPDATE audit_chain SET event_json = '{}' WHERE seq = %s", (seq,))


# ---------------------------------------------------------------------------
# Schema-wide conventions in the live database
# ---------------------------------------------------------------------------


def test_row_security_is_on_for_every_table_and_owned_by_no_service_role(s1_db: S1Db, engines) -> None:
    with engines["owner"].connect() as c:
        rows = c.execute(
            text(
                "SELECT c.relname, c.relrowsecurity, pg_get_userbyid(c.relowner) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r'"
            )
        ).all()
    by_name = {r[0]: r for r in rows}
    for t in M.ALL_TABLES:
        assert by_name[t][1], f"{t} has no row-level security"
        assert by_name[t][2] not in ("desk_app", "desk_worker", "s1_app", "s1_worker", *M.S4_ROLES)


def test_live_schema_has_no_floats_and_no_naive_times(engines) -> None:
    with engines["owner"].connect() as c:
        bad = c.execute(
            text(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'public' AND data_type IN "
                "('real', 'double precision', 'money', 'timestamp without time zone')"
            )
        ).all()
    assert bad == []


def test_money_round_trips_exactly(engines) -> None:
    from db_seed import seed_desk

    with engines["owner"].begin() as c:
        d = seed_desk(c, "money")
        big = Decimal("123456789012345678901234567890.123456789012")
        c.execute(
            text("UPDATE change_sets SET max_amount = :a WHERE id = :id"), {"a": big, "id": d.change_set}
        )
        got = c.execute(
            text("SELECT max_amount FROM change_sets WHERE id = :id"), {"id": d.change_set}
        ).scalar()
        assert got == big and isinstance(got, Decimal)
        assert c.execute(
            text("SELECT amount FROM decisions WHERE id = :id"), {"id": d.decision}
        ).scalar() == Decimal("12500.75")


@pytest.mark.parametrize(
    ("table", "column", "bad"),
    [
        ("change_sets", "id", "cs-1"),
        ("change_sets", "id", "dec_1"),
        ("change_sets", "work_item_id", "item_1"),
        ("decisions", "id", "xdec_1"),
        ("files", "id", "fil_"),
    ],
)
def test_contract_id_prefixes_are_enforced(engines, table: str, column: str, bad: str) -> None:
    from db_seed import seed_desk

    with engines["owner"].begin() as c:
        d = seed_desk(c, "ids")
    key = {"change_sets": d.change_set, "decisions": d.decision, "files": d.file}[table]
    with engines["owner"].begin() as c, pytest.raises(IntegrityError, match="prefix"):
        c.execute(text(f"UPDATE {table} SET {column} = :v WHERE id = :k"), {"v": bad, "k": key})


def test_domains_and_contract_rules_are_enforced(engines) -> None:
    from db_seed import seed_desk

    with engines["owner"].begin() as c:
        d = seed_desk(c, "dom")
    cases = [
        ("UPDATE change_sets SET state = 'done' WHERE id = :cs", "state_domain"),
        ("UPDATE change_sets SET purpose = 'mutation' WHERE id = :cs", "mutation_never_reaches_people"),
        ("UPDATE decisions SET status = 'decided' WHERE id = :dec", "decided_at_iff_closed"),
        ("UPDATE eval_examples SET data_kind = 'synthetic' WHERE desk_id = :d", "production_only"),
        ("UPDATE eval_examples SET strength = 'weak' WHERE desk_id = :d", "weak_iff_uncorrected"),
        ("UPDATE desk_members SET role = 'admin' WHERE desk_id = :d", "role_domain"),
        ("UPDATE jobs SET priority = 10 WHERE desk_id = :d", "priority_range"),
    ]
    for sql, constraint in cases:
        with engines["owner"].begin() as c, pytest.raises(IntegrityError, match=constraint):
            c.execute(text(sql), {"cs": d.change_set, "dec": d.decision, "d": d.desk})


def test_references_cannot_cross_desks(engines) -> None:
    from db_seed import seed_desk

    with engines["owner"].begin() as c:
        a = seed_desk(c, "xa")
        b = seed_desk(c, "xb")
    with engines["owner"].begin() as c, pytest.raises(IntegrityError, match="fk_change_ops"):
        c.execute(
            text(
                "INSERT INTO change_ops (desk_id, change_set_id, op_index, kind, op) VALUES (:d, :cs, 1, 'x', '{}')"
            ),
            {"d": a.desk, "cs": b.change_set},
        )


def test_instruction_givers_are_derived_by_the_database(engines) -> None:
    from db_seed import seed_desk

    with engines["owner"].begin() as c:
        d = seed_desk(c, "ins")
        got = c.execute(
            text("SELECT instruction_by FROM change_sets WHERE id = :id"), {"id": d.change_set}
        ).scalar()
    assert got == [d.instructor]

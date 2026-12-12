# ruff: noqa: E501  (SQL text)
"""S4 (migration 0006_one_package): identity, library, desk-scoped and operations tables, and the roles
``desk_identity``, ``desk_library``, ``desk_ops``, enforced by PostgreSQL itself.

Everything goes through real login roles with hand-written SQL: ``s1_app`` / ``s1_worker`` from
``conftest.py`` and, created here the same way, ``s4_identity``, ``s4_library``, ``s4_ops``. Synthetic
data only."""

from __future__ import annotations

import datetime as dt
import hashlib
import unicodedata
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from conftest import S1Db
from db_seed import SeededDesk, new_suffix, seed_desk

pytest.importorskip("sqlalchemy")
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError

from desk.store import models as M

S4_LOGINS = {
    "identity": ("s4_identity", "desk_identity"),
    "library": ("s4_library", "desk_library"),
    "ops": ("s4_ops", "desk_ops"),
}
SERVICE_ROLES = ("desk_app", "desk_worker", *M.S4_ROLES)
PRIVS = ("SELECT", "INSERT", "UPDATE", "DELETE")
ARGON = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$aGFzaGhhc2hoYXNoaGFzaA"


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


@pytest.fixture(scope="module")
def s4(s1_db: S1Db, engines) -> Iterator[dict[str, Engine]]:
    """Engines for the S4 login roles, plus the S1 ones."""
    with engines["owner"].begin() as c:
        for login, group in S4_LOGINS.values():
            if not c.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": login}).first():
                c.execute(text(f"CREATE ROLE {login} LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE {group}"))
    made = {k: create_engine(s1_db.url(login)) for k, (login, _) in S4_LOGINS.items()}
    try:
        yield {**engines, **made}
    finally:
        for e in made.values():
            e.dispose()


@dataclass(frozen=True)
class S4Desk:
    d: SeededDesk
    item: str
    checkout: str
    token: str  # the plain token (only its hash is stored)
    secret: str


def seed_s4(conn, d: SeededDesk) -> S4Desk:  # type: ignore[no-untyped-def]
    s = d.suffix
    out = S4Desk(
        d=d, item=f"itm_{s}", checkout=f"cko_{s}", token=f"tok-{uuid.uuid4().hex}", secret="forge.trigger"
    )
    p = {"d": d.desk, "s": s, "emp": d.employee, "fil": d.file, "itm": out.item, "cko": out.checkout,
         "tok": sha(out.token), "sha": "c" * 64}  # fmt: skip
    for sql in (
        "INSERT INTO work_items (id, desk_id, kind, title) VALUES (:itm, :d, 'entry_needed', '{\"key\": \"x\"}')",
        "INSERT INTO checkouts (id, desk_id, employee_id, file_id, file_version_id, sha256, media_type, size, expires_at) "
        "VALUES (:cko, :d, :emp, :fil, 'fv_a' || :s, :sha, 'application/vnd.ms-excel', 10, now() + interval '5 minutes')",
        "INSERT INTO employee_tokens (desk_id, employee_id, token_sha256) VALUES (:d, :emp, :tok)",
        "INSERT INTO desk_secrets (desk_id, name, ciphertext, key_id) VALUES (:d, 'forge.trigger', '\\x0102'::bytea, 'k1')",
    ):
        conn.execute(text(sql), p)
    return out


@pytest.fixture(scope="module")
def two(s4) -> tuple[S4Desk, S4Desk]:
    with s4["owner"].begin() as c:
        a, b = seed_desk(c, "s4a"), seed_desk(c, "s4b")
        return seed_s4(c, a), seed_s4(c, b)


def new_user(conn, label: str = "u") -> str:  # type: ignore[no-untyped-def]
    uid = f"usr_{label}{new_suffix()}"
    conn.execute(
        text(
            "INSERT INTO users (id, username, display_name, password_hash) VALUES (:id, :un, 'کاربر آزمایشی', :h)"
        ),
        {"id": uid, "un": uid.lower(), "h": ARGON},
    )
    return uid


def priv(conn, role: str, table: str, p: str) -> bool:  # type: ignore[no-untyped-def]
    sql = "SELECT has_table_privilege(:r, :t, :p)"
    if p != "DELETE":  # DELETE has no column form
        sql += " OR has_any_column_privilege(:r, :t, :p)"
    return bool(conn.execute(text(sql), {"r": role, "t": table, "p": p}).scalar_one())


# ---------------------------------------------------------------------------
# Roles and privileges
# ---------------------------------------------------------------------------


def test_s4_roles_are_nologin_and_cannot_bypass_row_security(s4) -> None:
    with s4["owner"].connect() as c:
        rows = c.execute(
            text(
                "SELECT rolname, rolcanlogin, rolsuper, rolbypassrls, rolcreaterole FROM pg_roles WHERE rolname = ANY(:r)"
            ),
            {"r": list(M.S4_ROLES)},
        ).all()
    assert {r[0] for r in rows} == set(M.S4_ROLES)
    assert all(not any(r[1:]) for r in rows)


@pytest.mark.parametrize("table", M.IDENTITY_TABLES + M.LIBRARY_TABLES)
def test_identity_and_library_tables_belong_to_one_role_each(s4, table: str) -> None:
    owner_role = "desk_identity" if table in M.IDENTITY_TABLES else "desk_library"
    with s4["owner"].connect() as c:
        for role in SERVICE_ROLES:
            for p in PRIVS:
                if role != owner_role:
                    assert not priv(c, role, table, p), (role, table, p)
        assert priv(c, owner_role, table, "SELECT")


def test_s4_roles_have_nothing_on_s1_tables_but_ops_job_states(s4) -> None:
    with s4["owner"].connect() as c:
        for role in M.S4_ROLES:
            for table in M.TABLES:
                for p in PRIVS:
                    expected = role == "desk_ops" and table == "jobs" and p == "SELECT"
                    assert priv(c, role, table, p) == expected, (role, table, p)
        for col in ("payload", "dedupe_key"):
            assert not c.execute(
                text("SELECT has_column_privilege('desk_ops', 'jobs', :c, 'SELECT')"), {"c": col}
            ).scalar_one()


def test_ops_reads_job_states_never_payloads(s4, two) -> None:
    with s4["ops"].connect() as c:
        states = c.execute(
            text("SELECT kind, state, last_error FROM jobs WHERE desk_id = :d"), {"d": two[1].d.desk}
        ).all()
        assert states  # across desks
    for col in ("payload", "dedupe_key", "*"):
        with s4["ops"].connect() as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(f"SELECT {col} FROM jobs"))


def test_s4_roles_count_as_app_for_the_s1_guards(s4) -> None:
    """desk_caller_kind() must not call them 'owner' (which the S1 triggers trust)."""
    for key, (login, _) in S4_LOGINS.items():
        with s4["owner"].connect() as c:
            c.execute(text(f"GRANT EXECUTE ON FUNCTION desk_caller_kind() TO {login}"))
            c.execute(text(f"SET LOCAL ROLE {login}"))
            assert c.execute(text("SELECT desk_caller_kind()")).scalar_one() == "app", key
            c.rollback()
    with s4["app"].connect() as c:
        assert c.execute(text("SELECT desk_caller_kind()")).scalar_one() == "app"
    with s4["worker"].connect() as c:
        assert c.execute(text("SELECT desk_caller_kind()")).scalar_one() == "worker"


def test_row_security_is_forced_on_by_policies_not_ownership(s4) -> None:
    with s4["owner"].connect() as c:
        rows = dict(
            c.execute(
                text(
                    "SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:t) AND relkind = 'r'"
                ),
                {"t": list(M.S4_TABLES)},
            ).all()
        )
        assert rows == {t: True for t in M.S4_TABLES}
        pol = {r[0] for r in c.execute(text("SELECT DISTINCT tablename FROM pg_policies"))}
        assert set(M.S4_TABLES) <= pol


# ---------------------------------------------------------------------------
# Identity: password hashes and sessions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["app", "worker", "library", "ops"])
def test_only_desk_identity_reads_password_hashes_and_sessions(s4, who: str) -> None:
    with s4["identity"].begin() as c:
        uid = new_user(c, "h")
        c.execute(
            text(
                "INSERT INTO user_sessions (user_id, token_sha256, expires_at) VALUES (:u, :t, now() + interval '12 hours')"
            ),
            {"u": uid, "t": sha(uid)},
        )
    with s4["identity"].connect() as c:
        assert (
            c.execute(text("SELECT password_hash FROM users WHERE id = :u"), {"u": uid}).scalar_one() == ARGON
        )
        assert (
            c.execute(text("SELECT count(*) FROM user_sessions WHERE user_id = :u"), {"u": uid}).scalar_one()
            == 1
        )
    for sql in (
        "SELECT password_hash FROM users",
        "SELECT id FROM users",
        "SELECT * FROM user_sessions",
        "SELECT token_sha256 FROM user_sessions",
        "SELECT count(*) FROM login_attempts",
    ):
        ctx = M.acting_as(s4["app"], uid) if who == "app" else s4[who].begin()
        with ctx as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql))
    with s4["owner"].connect() as c:
        for role in ("desk_app", "desk_worker", "desk_library", "desk_ops"):
            assert not c.execute(
                text("SELECT has_column_privilege(:r, 'users', 'password_hash', 'SELECT')"), {"r": role}
            ).scalar_one()


def test_sessions_store_a_hash_and_live_at_most_seven_days(s4) -> None:
    with s4["identity"].begin() as c:
        uid = new_user(c, "s")
    bad = [
        (
            "INSERT INTO user_sessions (user_id, token_sha256, expires_at) VALUES (:u, 'plain-cookie-value', now() + interval '1 hour')",
            "token_sha256_sha256",
        ),
        (
            "INSERT INTO user_sessions (user_id, token_sha256, expires_at) VALUES (:u, :t, now() + interval '8 days')",
            "lifetime",
        ),
        (
            "INSERT INTO user_sessions (user_id, token_sha256, expires_at) VALUES (:u, :t, now() - interval '1 hour')",
            "lifetime",
        ),
    ]
    for sql, constraint in bad:
        with s4["identity"].begin() as c, pytest.raises(IntegrityError, match=constraint):
            c.execute(text(sql), {"u": uid, "t": sha(uid + sql)})


def test_password_hashes_are_argon2id_and_usernames_canonical(s4) -> None:
    for col, val, constraint in (
        ("password_hash", "pbkdf2_sha256$1$x$y", "password_hash_argon2id"),
        ("username", "Mixed.Case", "username_canonical"),
        ("locale", "de", "locale_domain"),
    ):
        with s4["identity"].begin() as c, pytest.raises(IntegrityError, match=constraint):
            uid = new_user(c, "c")
            c.execute(text(f"UPDATE users SET {col} = :v WHERE id = :u"), {"v": val, "u": uid})


def test_subject_ids_never_change_and_people_are_never_deleted(s4) -> None:
    with s4["identity"].begin() as c:
        uid = new_user(c, "k")
        c.execute(
            text("UPDATE users SET display_name = 'نام تازه', disabled_at = now() WHERE id = :u"), {"u": uid}
        )
    for sql in ("UPDATE users SET id = 'usr_other' WHERE id = :u", "DELETE FROM users WHERE id = :u"):
        with s4["identity"].begin() as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql), {"u": uid})
    with s4["identity"].begin() as c, pytest.raises(IntegrityError, match="id_prefix"):
        c.execute(text("INSERT INTO users (id, username, display_name) VALUES ('kc-sub-1', 'x1', 'x')"))


def test_groups_and_external_links(s4) -> None:
    with s4["identity"].begin() as c:
        uid = new_user(c, "g")
        gid = f"grp_{new_suffix()}"
        c.execute(text("INSERT INTO groups (id, name) VALUES (:g, 'حسابداری ' || :g)"), {"g": gid})
        c.execute(text("INSERT INTO group_members (group_id, user_id) VALUES (:g, :u)"), {"g": gid, "u": uid})
        c.execute(
            text(
                "INSERT INTO identity_links (provider, external_subject, user_id) VALUES ('keycloak', :x, :u)"
            ),
            {"x": f"kc-{uid}", "u": uid},
        )
        got = c.execute(
            text("SELECT user_id FROM identity_links WHERE provider = 'keycloak' AND external_subject = :x"),
            {"x": f"kc-{uid}"},
        ).scalar_one()
    assert got == uid
    with s4["identity"].begin() as c, pytest.raises(IntegrityError):
        c.execute(
            text(
                "INSERT INTO identity_links (provider, external_subject, user_id) VALUES ('keycloak', :x, :u)"
            ),
            {"x": f"kc-{uid}", "u": uid},
        )


def test_login_attempts_keep_the_limit_stateless(s4) -> None:
    addr = f"10.0.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"
    with s4["identity"].begin() as c:
        for _ in range(10):
            c.execute(
                text("INSERT INTO login_attempts (address, username, ok) VALUES (:a, 'x', false)"),
                {"a": addr},
            )
        n = c.execute(
            text(
                "SELECT count(*) FROM login_attempts WHERE address = :a AND NOT ok AND at > now() - interval '15 minutes'"
            ),
            {"a": addr},
        ).scalar_one()
    assert n == 10


# ---------------------------------------------------------------------------
# Desk-scoped tables: cross-desk isolation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table", M.S4_DESK_TABLES)
def test_member_of_a_reads_no_s4_row_of_b(s4, two, table: str) -> None:
    a, b = two
    with M.acting_as(s4["app"], a.d.owner) as c:
        assert (
            c.execute(text(f"SELECT count(*) FROM {table} WHERE desk_id = :d"), {"d": a.d.desk}).scalar_one()
            >= 1
        )
        assert (
            c.execute(text(f"SELECT count(*) FROM {table} WHERE desk_id = :d"), {"d": b.d.desk}).scalar_one()
            == 0
        )
        desks = {r[0] for r in c.execute(text(f"SELECT DISTINCT desk_id FROM {table}"))}
        assert a.d.desk in desks and b.d.desk not in desks
    with M.acting_as(s4["app"], "usr_nobody", groups=[a.d.group]) as c:  # through a group
        assert (
            c.execute(text(f"SELECT count(*) FROM {table} WHERE desk_id = :d"), {"d": a.d.desk}).scalar_one()
            >= 1
        )


@pytest.mark.parametrize("table", M.S4_DESK_TABLES)
def test_no_actor_sees_no_s4_row(s4, two, table: str) -> None:
    with s4["app"].begin() as c:
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0
    with s4["worker"].begin() as c:  # a worker with no desk set
        assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0


@pytest.mark.parametrize("table", M.S4_DESK_TABLES)
def test_worker_serving_a_sees_and_writes_nothing_of_b(s4, two, table: str) -> None:
    a, b = two
    with M.as_service(s4["worker"], a.d.desk) as c:
        assert (
            c.execute(text(f"SELECT count(*) FROM {table} WHERE desk_id = :d"), {"d": a.d.desk}).scalar_one()
            >= 1
        )
        assert (
            c.execute(text(f"SELECT count(*) FROM {table} WHERE desk_id = :d"), {"d": b.d.desk}).scalar_one()
            == 0
        )
    if table == "work_items":
        with M.as_service(s4["worker"], a.d.desk) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(
                text("INSERT INTO work_items (id, desk_id, kind, title) VALUES (:i, :d, 'other', '{}')"),
                {"i": f"itm_x{new_suffix()}", "d": b.d.desk},
            )
        with M.as_service(s4["worker"], a.d.desk) as c:
            n = c.execute(
                text("UPDATE work_items SET priority = 1 WHERE desk_id = :d"), {"d": b.d.desk}
            ).rowcount
            assert n == 0


def test_app_never_reads_token_hashes_or_secret_ciphertext(s4, two) -> None:
    a, _ = two
    for sql in (
        "SELECT token_sha256 FROM employee_tokens",
        "SELECT * FROM employee_tokens",
        "SELECT ciphertext FROM desk_secrets",
        "SELECT * FROM desk_secrets",
    ):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql))
    with M.acting_as(s4["app"], a.d.owner) as c:
        assert c.execute(text("SELECT name FROM desk_secrets")).scalars().all() == [a.secret]
        assert c.execute(text("SELECT employee_id FROM employee_tokens")).scalars().all() == [a.d.employee]


def test_app_writes_nothing_on_checkouts_tokens_secrets(s4, two) -> None:
    a, _ = two
    for sql in (
        "UPDATE checkouts SET used_at = NULL",
        "DELETE FROM checkouts",
        "UPDATE employee_tokens SET revoked_at = NULL",
        "INSERT INTO desk_secrets (desk_id, name, ciphertext, key_id) VALUES (:d, 'x', '\\x01'::bytea, 'k1')",
        "UPDATE work_items SET status = 'done'",
        "DELETE FROM work_items",
    ):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql), {"d": a.d.desk})


def test_a_person_asks_the_desk_only_as_themself(s4, two) -> None:
    a, b = two
    ins = "INSERT INTO work_items (id, desk_id, kind, title, instructions, requested_by_id) VALUES (:i, :d, 'person_request', '{\"key\": \"ask\"}', 'فاکتور ۱۲۳ را ثبت کن', :by)"
    with M.acting_as(s4["app"], a.d.owner) as c:
        c.execute(text(ins), {"i": f"itm_ok{new_suffix()}", "d": a.d.desk, "by": a.d.owner})
    for d, by in ((a.d.desk, a.d.approver), (b.d.desk, a.d.owner), (a.d.desk, None)):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(text(ins), {"i": f"itm_no{new_suffix()}", "d": d, "by": by})
    for col, val in (("status", "'claimed'"), ("claimed_by", f"'{a.d.employee}'"), ("completed_at", "now()")):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(
                text(
                    f"INSERT INTO work_items (id, desk_id, kind, title, requested_by_id, {col}) VALUES (:i, :d, 'person_request', '{{}}', :by, {val})"
                ),
                {"i": f"itm_c{new_suffix()}", "d": a.d.desk, "by": a.d.owner},
            )


def test_only_requesting_roles_ask_and_only_for_a_plain_request(s4, two) -> None:
    """A person's work item is a plain request: a requesting role, kind person_request, never above the
    default priority, and refs only to objects of the same desk. The queue cannot be flooded with pipeline kinds or urgent
    items, nor point an AI employee at another desk's objects."""
    a, b = two
    cols = "id, desk_id, kind, title, instructions, requested_by_id"
    ok = f"INSERT INTO work_items ({cols}, refs) VALUES (:i, :d, 'person_request', '{{\"key\": \"ask\"}}', 'x', :by, CAST(:refs AS jsonb))"
    with M.acting_as(s4["app"], a.d.owner) as c:  # owner, with a ref to a file of the desk
        c.execute(text(ok), {"i": f"itm_ok{new_suffix()}", "d": a.d.desk, "by": a.d.owner,
                             "refs": f'{{"file_id": "{a.d.file}", "change_set_id": "{a.d.change_set}"}}'})  # fmt: skip
    with M.acting_as(s4["app"], "usr_g" + new_suffix(), groups=[a.d.group]) as c:  # member role, via group
        by = c.execute(text("SELECT desk_actor()")).scalar_one()
        c.execute(text(ok), {"i": f"itm_g{new_suffix()}", "d": a.d.desk, "by": by, "refs": "{}"})
    # the approver holds no requesting role
    with M.acting_as(s4["app"], a.d.approver) as c, pytest.raises(DBAPIError, match="row-level security"):
        c.execute(text(ok), {"i": f"itm_ap{new_suffix()}", "d": a.d.desk, "by": a.d.approver, "refs": "{}"})
    # refs into desk B, unknown keys, non-string values
    for refs in (
        f'{{"file_id": "{b.d.file}"}}',
        f'{{"change_set_id": "{b.d.change_set}"}}',
        '{"file_id": "fil_doesnotexist"}',
        '{"url": "http://example.invalid/"}',
        '{"file_id": 7}',
    ):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(text(ok), {"i": f"itm_r{new_suffix()}", "d": a.d.desk, "by": a.d.owner, "refs": refs})
    # another kind, or a priority above the default
    for col, val in (("kind", "'other'"), ("kind", "'entry_needed'"), ("kind", "'report_due'")):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(
                text(
                    f"INSERT INTO work_items (id, desk_id, title, requested_by_id, {col}) VALUES (:i, :d, '{{}}', :by, {val})"
                ),
                {"i": f"itm_k{new_suffix()}", "d": a.d.desk, "by": a.d.owner},
            )
    ins = "INSERT INTO work_items (id, desk_id, kind, title, requested_by_id, {col}) VALUES (:i, :d, 'person_request', '{{}}', :by, {val})"
    for col, val in (("priority", "0"), ("priority", "4")):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(
                text(ins.format(col=col, val=val)),
                {"i": f"itm_p{new_suffix()}", "d": a.d.desk, "by": a.d.owner},
            )
    for col, val in (("priority", "5"), ("priority", "9"), ("role", "'bookkeeper'")):  # contract DeskRequest
        with M.acting_as(s4["app"], a.d.owner) as c:
            c.execute(
                text(ins.format(col=col, val=val)),
                {"i": f"itm_q{new_suffix()}", "d": a.d.desk, "by": a.d.owner},
            )
    with s4["owner"].connect() as c:
        assert c.execute(
            text("SELECT count(*) FROM work_items WHERE desk_id = :d AND requested_by_id IS NOT NULL AND (priority < 5 OR kind <> 'person_request')"),
            {"d": a.d.desk},
        ).scalar_one() == 0  # fmt: skip


def test_work_item_claims_are_held_in_the_database(s4, two) -> None:
    a, _ = two
    with M.as_service(s4["worker"], a.d.desk) as c, pytest.raises(IntegrityError, match="claim_held"):
        c.execute(text("UPDATE work_items SET status = 'claimed' WHERE id = :i"), {"i": a.item})
    with M.as_service(s4["worker"], a.d.desk) as c, pytest.raises(IntegrityError, match="fk_work_items"):
        c.execute(
            text(
                "UPDATE work_items SET status = 'claimed', claimed_by = :e, claim_expires_at = now() + interval '10 minutes' WHERE id = :i"
            ),
            {"i": a.item, "e": two[1].d.employee},  # an employee of desk B
        )
    with M.as_service(s4["worker"], a.d.desk) as c:
        c.execute(
            text(
                "UPDATE work_items SET status = 'claimed', claimed_by = :e, claim_expires_at = now() + interval '10 minutes' WHERE id = :i"
            ),
            {"i": a.item, "e": a.d.employee},
        )
        c.execute(
            text(
                "UPDATE work_items SET status = 'queued', claimed_by = NULL, claim_expires_at = NULL WHERE id = :i"
            ),
            {"i": a.item},
        )


def test_a_checkout_works_once(s4, two) -> None:
    a, b = two
    cko = f"cko_{new_suffix()}"
    with M.as_service(s4["worker"], a.d.desk) as c:
        c.execute(
            text(
                "INSERT INTO checkouts (id, desk_id, employee_id, file_id, file_version_id, sha256, media_type, size, expires_at) "
                "VALUES (:k, :d, :e, :f, :v, :h, 'text/csv', 3, now() + interval '5 minutes')"
            ),
            {
                "k": cko,
                "d": a.d.desk,
                "e": a.d.employee,
                "f": a.d.file,
                "v": f"fv_a{a.d.suffix}",
                "h": "d" * 64,
            },
        )
    redeem = "SELECT employee_id FROM checkout_redeem(:k, :h)"
    with M.as_service(s4["worker"], b.d.desk) as c:
        assert c.execute(text(redeem), {"k": cko, "h": sha(b.token)}).all() == []  # other desk's token
    with M.as_service(s4["worker"], a.d.desk) as c:
        assert c.execute(text(redeem), {"k": cko, "h": sha(a.token)}).one() == (a.d.employee,)
    with M.as_service(s4["worker"], a.d.desk) as c:
        assert c.execute(text(redeem), {"k": cko, "h": sha(a.token)}).all() == []  # once
    with s4["owner"].connect() as c:
        assert (
            c.execute(text("SELECT used_at FROM checkouts WHERE id = :k"), {"k": cko}).scalar_one()
            is not None
        )


def test_checkout_redeem_is_the_only_way_to_mark_a_checkout_used(s4, two) -> None:
    """The worker has no UPDATE on checkouts at all: a direct UPDATE would skip the employee and stop checks
    that checkout_redeem makes."""
    a, _ = two
    with M.as_service(s4["worker"], a.d.desk) as c:
        cko = _checkout(c, a.d)
    for sql in (
        "UPDATE checkouts SET used_at = now() WHERE id = :k AND used_at IS NULL",
        "UPDATE checkouts SET used_at = NULL WHERE id = :k",
        "UPDATE checkouts SET expires_at = expires_at WHERE id = :k",
        "DELETE FROM checkouts WHERE id = :k",
    ):
        with M.as_service(s4["worker"], a.d.desk) as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql), {"k": cko})
    with s4["owner"].connect() as c:
        for p in ("UPDATE", "DELETE"):
            assert not c.execute(
                text("SELECT has_table_privilege('desk_worker', 'checkouts', :p)"), {"p": p}
            ).scalar_one()
        assert not c.execute(
            text("SELECT has_any_column_privilege('desk_worker', 'checkouts', 'UPDATE')")
        ).scalar_one()
        assert c.execute(text("SELECT used_at FROM checkouts WHERE id = :k"), {"k": cko}).scalar_one() is None


def _checkout(
    c, d: SeededDesk, *, created: str = "now()", expires: str = "now() + interval '5 minutes'"
) -> str:  # type: ignore[no-untyped-def]
    cko = f"cko_{new_suffix()}"
    c.execute(
        text(
            "INSERT INTO checkouts (id, desk_id, employee_id, file_id, file_version_id, sha256, media_type, size, created_at, expires_at) "
            f"VALUES (:k, :d, :e, :f, :v, :h, 'text/csv', 3, {created}, {expires})"
        ),
        {"k": cko, "d": d.desk, "e": d.employee, "f": d.file, "v": f"fv_a{d.suffix}", "h": "d" * 64},
    )
    return cko


def test_the_app_never_reads_a_checkout_id(s4, two) -> None:
    """The checkout id is the download capability: a desk member must not be able to read (or probe for) an
    unused checkout of an AI employee; redemption also needs that employee's own live token."""
    a, b = two
    for sql in (
        "SELECT id FROM checkouts",
        "SELECT * FROM checkouts",
        "SELECT count(*) FROM checkouts WHERE id = :k",
        "SELECT c FROM checkouts c",
    ):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql), {"k": a.checkout})
    with M.acting_as(s4["app"], a.d.owner) as c:  # the rest of the row stays visible to members
        rows = c.execute(
            text("SELECT employee_id, file_version_id, expires_at, used_at FROM checkouts")
        ).all()
        assert rows and {r[0] for r in rows} == {a.d.employee}
    with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text("SELECT * FROM checkout_redeem(:k, :h)"), {"k": a.checkout, "h": sha(a.token)})
    # redemption is bound to the checkout's own employee: desk B's token cannot redeem desk A's checkout
    with M.as_service(s4["worker"], a.d.desk) as c:
        cko = _checkout(c, a.d)
    redeem = "SELECT employee_id, file_version_id FROM checkout_redeem(:k, :h)"
    with s4["worker"].begin() as c:
        assert c.execute(text(redeem), {"k": cko, "h": sha(b.token)}).all() == []
        assert c.execute(text(redeem), {"k": cko, "h": sha("not-a-token")}).all() == []
        assert c.execute(text(redeem), {"k": cko, "h": sha(a.token)}).one() == (
            a.d.employee,
            f"fv_a{a.d.suffix}",
        )
        assert c.execute(text(redeem), {"k": cko, "h": sha(a.token)}).all() == []  # once


def test_a_stopped_employee_neither_redeems_nor_resolves(s4, s1_db) -> None:
    """The per-employee stop flag is a kill switch for the bearer token: a stopped employee's live token
    neither redeems a checkout nor resolves for the MCP server. Its own desk, so the shared seed stays live."""
    with s4["owner"].begin() as c:
        d = seed_s4(c, seed_desk(c, "s4stop"))
        c.execute(
            text(
                "UPDATE employees SET stopped = true, stopped_reason = 'test' WHERE desk_id = :d AND id = :e"
            ),
            {"d": d.d.desk, "e": d.d.employee},
        )
    with s4["worker"].begin() as c:
        assert (
            c.execute(
                text("SELECT * FROM checkout_redeem(:k, :h)"), {"k": d.checkout, "h": sha(d.token)}
            ).all()
            == []
        )
        assert c.execute(text("SELECT * FROM employee_token_resolve(:h)"), {"h": sha(d.token)}).all() == []
    with s4["owner"].connect() as c:
        assert (
            c.execute(text("SELECT used_at FROM checkouts WHERE id = :k"), {"k": d.checkout}).scalar_one()
            is None
        )
        assert (
            c.execute(
                text("SELECT last_used_at FROM employee_tokens WHERE token_sha256 = :h"), {"h": sha(d.token)}
            ).scalar_one()
            is None
        )
    with s4["owner"].begin() as c:  # resumed: both work again
        c.execute(
            text(
                "UPDATE employees SET stopped = false, stopped_reason = NULL WHERE desk_id = :d AND id = :e"
            ),
            {"d": d.d.desk, "e": d.d.employee},
        )
    with s4["worker"].begin() as c:
        assert c.execute(
            text("SELECT employee_id FROM checkout_redeem(:k, :h)"), {"k": d.checkout, "h": sha(d.token)}
        ).one() == (d.d.employee,)
        assert c.execute(
            text("SELECT employee_id FROM employee_token_resolve(:h)"), {"h": sha(d.token)}
        ).one() == (d.d.employee,)


def test_an_expired_checkout_cannot_be_marked_used(s4, two) -> None:
    a, _ = two
    with s4["owner"].begin() as c:
        cko = _checkout(
            c, a.d, created="now() - interval '10 minutes'", expires="now() - interval '5 minutes'"
        )
    with s4["worker"].begin() as c:
        assert (
            c.execute(text("SELECT * FROM checkout_redeem(:k, :h)"), {"k": cko, "h": sha(a.token)}).all()
            == []
        )
    with s4["owner"].connect() as c:
        assert c.execute(text("SELECT used_at FROM checkouts WHERE id = :k"), {"k": cko}).scalar_one() is None
    for created, expires in (
        ("now()", "now() - interval '1 second'"),
        ("now()", "now() + interval '2 hours'"),
    ):
        with (
            M.as_service(s4["worker"], a.d.desk) as c,
            pytest.raises(IntegrityError, match="checkouts_lifetime"),
        ):
            _checkout(c, a.d, created=created, expires=expires)


def test_employee_tokens_resolve_by_hash_only_while_live(s4, two) -> None:
    a, b = two
    resolve = "SELECT desk_id, employee_id, stopped FROM employee_token_resolve(:h)"
    with s4["worker"].begin() as c:  # no desk set yet: the token says which desk
        assert c.execute(text(resolve), {"h": sha(b.token)}).one() == (b.d.desk, b.d.employee, False)
        assert c.execute(text(resolve), {"h": sha("wrong")}).all() == []
        assert c.execute(text(resolve), {"h": b.token}).all() == []  # the plain token is not stored
    with s4["owner"].connect() as c:
        assert c.execute(
            text("SELECT last_used_at IS NOT NULL FROM employee_tokens WHERE token_sha256 = :h"),
            {"h": sha(b.token)},
        ).scalar_one()
    with M.acting_as(s4["app"], b.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text(resolve), {"h": sha(b.token)})
    with s4["owner"].begin() as c, pytest.raises(IntegrityError, match="token_sha256_sha256"):
        c.execute(
            text(
                "INSERT INTO employee_tokens (desk_id, employee_id, token_sha256) VALUES (:d, :e, 'plain-token')"
            ),
            {"d": a.d.desk, "e": a.d.employee},
        )
    # expired and revoked tokens do not resolve; a revoked token cannot be revived
    expired, revoked = f"tok-e-{uuid.uuid4().hex}", f"tok-r-{uuid.uuid4().hex}"
    with M.as_service(s4["worker"], a.d.desk) as c:
        c.execute(
            text(
                "INSERT INTO employee_tokens (desk_id, employee_id, token_sha256, created_at, expires_at) VALUES "
                "(:d, :e, :x, now() - interval '2 days', now() - interval '1 day'), (:d, :e, :r, now(), NULL)"
            ),
            {"d": a.d.desk, "e": a.d.employee, "x": sha(expired), "r": sha(revoked)},
        )
        c.execute(
            text("UPDATE employee_tokens SET revoked_at = now() WHERE token_sha256 = :r"), {"r": sha(revoked)}
        )
    with M.as_service(s4["worker"], a.d.desk) as c:
        assert (
            c.execute(
                text("UPDATE employee_tokens SET revoked_at = NULL WHERE token_sha256 = :r"),
                {"r": sha(revoked)},
            ).rowcount
            == 0
        )
        assert c.execute(text(resolve), {"h": sha(expired)}).all() == []
        assert c.execute(text(resolve), {"h": sha(revoked)}).all() == []
        assert c.execute(text(resolve), {"h": sha(a.token)}).one() == (a.d.desk, a.d.employee, False)
    with M.as_service(s4["worker"], a.d.desk) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(
            text("UPDATE employee_tokens SET token_sha256 = :h WHERE desk_id = :d"),
            {"h": "e" * 64, "d": a.d.desk},
        )


def test_desk_secrets_are_written_by_the_worker_of_their_desk(s4, two) -> None:
    a, b = two
    with M.as_service(s4["worker"], a.d.desk) as c:
        c.execute(
            text(
                "UPDATE desk_secrets SET ciphertext = '\\x0304'::bytea, key_id = 'k2', updated_at = now() WHERE desk_id = :d"
            ),
            {"d": a.d.desk},
        )
        assert (
            c.execute(
                text("SELECT ciphertext FROM desk_secrets WHERE desk_id = :d"), {"d": a.d.desk}
            ).scalar_one()
            == b"\x03\x04"
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM desk_secrets WHERE desk_id = :d"), {"d": b.d.desk}
            ).scalar_one()
            == 0
        )
    with M.as_service(s4["worker"], a.d.desk) as c, pytest.raises(DBAPIError, match="row-level security"):
        c.execute(
            text(
                "INSERT INTO desk_secrets (desk_id, name, ciphertext, key_id) VALUES (:d, 'stolen', '\\x01'::bytea, 'k1')"
            ),
            {"d": b.d.desk},
        )


# ---------------------------------------------------------------------------
# Operations: feedback, client errors, usage, system state
# ---------------------------------------------------------------------------


def test_feedback_is_filed_as_oneself_and_triaged_by_ops(s4, two) -> None:
    a, b = two
    ins = "INSERT INTO feedback (id, kind, body, submitted_by_id, desk_id, context) VALUES (:i, 'bug', 'دکمه کار نمی‌کند', :by, :d, CAST(:ctx AS jsonb))"
    mine = f"fbk_{new_suffix()}"
    ctx = '{"screen": "change_review", "change_set_id": "cs_1", "app_version": "1.0.0", "lang": "fa"}'
    with M.acting_as(s4["app"], a.d.owner) as c:
        c.execute(text(ins), {"i": mine, "by": a.d.owner, "d": a.d.desk, "ctx": ctx})
        c.execute(text(ins), {"i": f"fbk_{new_suffix()}", "by": a.d.owner, "d": None, "ctx": "{}"})
    for by, d in ((a.d.approver, a.d.desk), (a.d.owner, b.d.desk)):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(text(ins), {"i": f"fbk_{new_suffix()}", "by": by, "d": d, "ctx": "{}"})
    with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(
            text(
                "INSERT INTO feedback (id, kind, body, submitted_by_id, status) VALUES (:i, 'bug', 'x', :by, 'fixed')"
            ),
            {"i": f"fbk_{new_suffix()}", "by": a.d.owner},
        )
    with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text("UPDATE feedback SET status = 'declined' WHERE id = :i"), {"i": mine})
    with M.acting_as(s4["app"], a.d.approver) as c:  # someone else's feedback is invisible
        assert c.execute(text("SELECT count(*) FROM feedback WHERE id = :i"), {"i": mine}).scalar_one() == 0
    with M.acting_as(s4["app"], a.d.owner) as c:
        assert (
            c.execute(
                text("SELECT context->>'change_set_id' FROM feedback WHERE id = :i"), {"i": mine}
            ).scalar_one()
            == "cs_1"
        )
    with s4["ops"].begin() as c, pytest.raises(IntegrityError, match="fixed_names_version"):
        c.execute(text("UPDATE feedback SET status = 'fixed' WHERE id = :i"), {"i": mine})
    with s4["ops"].begin() as c:
        c.execute(
            text(
                "UPDATE feedback SET status = 'fixed', fixed_in_version = '1.0.1', updated_at = now() WHERE id = :i"
            ),
            {"i": mine},
        )
    for sql in ("UPDATE feedback SET body = 'x' WHERE id = :i", "DELETE FROM feedback WHERE id = :i"):
        with s4["ops"].begin() as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql), {"i": mine})


def test_feedback_screenshots_are_the_submitters_own_uploads(s4, two) -> None:
    """A screenshot is referenced by its upload row, owned by the uploader: never by a bare content hash
    (which could name desk evidence) and never by someone else's upload."""
    a, _ = two
    up = "INSERT INTO feedback_uploads (sha256, media_type, uploaded_by_id) VALUES (:h, 'image/png', :by) RETURNING id"
    ins = "INSERT INTO feedback (id, kind, body, submitted_by_id, screenshot_upload_id) VALUES (:i, 'bug', 'تصویر', :by, :u)"
    with M.acting_as(s4["app"], a.d.owner) as c:
        mine = c.execute(text(up), {"h": "e" * 64, "by": a.d.owner}).scalar_one()
        c.execute(text(ins), {"i": f"fbk_{new_suffix()}", "by": a.d.owner, "u": mine})
    with M.acting_as(s4["app"], a.d.approver) as c, pytest.raises(DBAPIError, match="row-level security"):
        c.execute(text(ins), {"i": f"fbk_{new_suffix()}", "by": a.d.approver, "u": mine})
    with M.acting_as(s4["app"], a.d.approver) as c:  # nor can they see the owner's upload
        assert c.execute(text("SELECT count(*) FROM feedback_uploads")).scalar_one() == 0
    for by in (a.d.owner, None):  # an upload is recorded only as the acting user
        with M.acting_as(s4["app"], a.d.approver) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(text(up), {"h": "e" * 64, "by": by})
    # a bare hash (here: the seeded checkout's evidence hash) is not accepted at all
    with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="screenshot_sha256"):
        c.execute(
            text(
                "INSERT INTO feedback (id, kind, body, submitted_by_id, screenshot_sha256) VALUES (:i, 'bug', 'x', :by, :h)"
            ),
            {"i": f"fbk_{new_suffix()}", "by": a.d.owner, "h": "c" * 64},
        )
    with s4["ops"].connect() as c:  # the admin's list can serve it
        assert (
            c.execute(text("SELECT sha256 FROM feedback_uploads WHERE id = :u"), {"u": mine}).scalar_one()
            == "e" * 64
        )


@pytest.mark.parametrize("table", ["client_errors", "usage_events"])
def test_the_app_appends_logs_as_the_acting_user_and_never_reads_them(s4, two, table: str) -> None:
    a, b = two
    if table == "client_errors":
        ins = "INSERT INTO client_errors (kind, user_id, desk_id, screen, message) VALUES ('render_error', :u, :d, 'viewer', 'boom')"
    else:
        ins = "INSERT INTO usage_events (method, route, user_id, desk_id, status, duration_ms) VALUES ('GET', '/desks/{d}', :u, :d, 200, 12)"
    with M.acting_as(s4["app"], a.d.owner) as c:
        c.execute(text(ins), {"u": a.d.owner, "d": a.d.desk})
    with s4["app"].begin() as c:  # before sign-in: no person
        c.execute(text(ins), {"u": None, "d": None})
    for u, d in ((a.d.approver, None), (a.d.owner, b.d.desk)):
        with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="row-level security"):
            c.execute(text(ins), {"u": u, "d": d})
    with s4["app"].begin() as c, pytest.raises(DBAPIError, match="row-level security"):
        c.execute(text(ins), {"u": a.d.owner, "d": None})  # no actor cannot name one
    with M.acting_as(s4["app"], a.d.owner) as c, pytest.raises(DBAPIError, match="permission denied"):
        c.execute(text(f"SELECT count(*) FROM {table}"))
    with s4["ops"].connect() as c:
        assert (
            c.execute(text(f"SELECT count(*) FROM {table} WHERE desk_id = :d"), {"d": a.d.desk}).scalar_one()
            >= 1
        )


def test_system_state_is_read_by_all_and_written_by_ops(s4) -> None:
    key = f"maintenance.{new_suffix()}"
    with s4["ops"].begin() as c:
        c.execute(
            text("INSERT INTO system_state (key, value, updated_by) VALUES (:k, 'true', 'usr_admin')"),
            {"k": key},
        )
    with s4["worker"].connect() as c:
        assert (
            c.execute(text("SELECT value FROM system_state WHERE key = :k"), {"k": key}).scalar_one() is True
        )
    with s4["app"].connect() as c:
        assert (
            c.execute(text("SELECT value FROM system_state WHERE key = :k"), {"k": key}).scalar_one() is True
        )
    for who in ("app", "worker"):
        with s4[who].begin() as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text("UPDATE system_state SET value = 'false' WHERE key = :k"), {"k": key})


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------


def _node(c, parent: int | None, name: str, kind: str = "folder", sha256: str | None = None) -> int:  # type: ignore[no-untyped-def]
    return c.execute(
        text(
            "INSERT INTO library_nodes (parent_id, name, kind, sha256, size) VALUES (:p, :n, :k, :h, :s) RETURNING id"
        ),
        {"p": parent, "n": name, "k": kind, "h": sha256, "s": None if sha256 is None else 7},
    ).scalar_one()


def test_library_nodes_versions_locks_and_acl(s4) -> None:
    root_name = f"Desk {new_suffix()}"
    persian = unicodedata.normalize("NFC", "خرید ۱۴۰۵.xlsx")
    with s4["library"].begin() as c:
        root = _node(c, None, root_name)
        books = _node(c, root, "Books")
        f = _node(c, books, persian, "file", "a" * 64)
        assert f >= 1  # the integer stored in nc_file_id
        c.execute(
            text(
                "INSERT INTO library_versions (node_id, version_no, sha256, size, author_kind, author_id) VALUES (:n, 1, :h, 7, 'person', 'usr_x')"
            ),
            {"n": f, "h": "a" * 64},
        )
        c.execute(text("UPDATE library_versions SET label = 'cs_1 bookkeeper' WHERE node_id = :n"), {"n": f})
        c.execute(
            text(
                "INSERT INTO library_locks (node_id, holder_kind, holder_id) VALUES (:n, 'service', 'applier')"
            ),
            {"n": f},
        )
        c.execute(
            text(
                "INSERT INTO library_acl (node_id, principal_kind, principal_id, can_read, can_write) VALUES (:n, 'user', 'usr_x', true, true)"
            ),
            {"n": books},
        )
        assert (
            c.execute(text("SELECT name FROM library_nodes WHERE id = :n"), {"n": f}).scalar_one() == persian
        )
    with s4["library"].begin() as c, pytest.raises(IntegrityError, match="pk_library_locks"):
        c.execute(
            text(
                "INSERT INTO library_locks (node_id, holder_kind, holder_id) VALUES (:n, 'person', 'usr_y')"
            ),
            {"n": f},
        )
    with s4["library"].begin() as c, pytest.raises(IntegrityError, match="uq_library_nodes_live_name"):
        _node(c, books, persian, "file", "b" * 64)
    with s4["library"].begin() as c, pytest.raises(IntegrityError, match="uq_library_versions"):
        c.execute(
            text("INSERT INTO library_versions (node_id, version_no, sha256, size) VALUES (:n, 1, :h, 7)"),
            {"n": f, "h": "b" * 64},
        )
    with s4["library"].begin() as c:  # soft-delete frees the name; the id stays
        c.execute(text("UPDATE library_nodes SET deleted_at = now() WHERE id = :n"), {"n": f})
        assert _node(c, books, persian, "file", "b" * 64) != f
    for sql in (
        "UPDATE library_versions SET sha256 = repeat('c', 64) WHERE node_id = :n",
        "DELETE FROM library_versions WHERE node_id = :n",
        "DELETE FROM library_nodes WHERE id = :n",
        "UPDATE library_versions SET node_id = node_id WHERE node_id = :n",
        "UPDATE library_nodes SET kind = 'folder' WHERE id = :n",
    ):
        with s4["library"].begin() as c, pytest.raises(DBAPIError, match="permission denied"):
            c.execute(text(sql), {"n": f})


@pytest.mark.parametrize(
    ("name", "kind", "sha256", "constraint"),
    [
        ("..", "folder", None, "name_segment"),
        (".", "folder", None, "name_segment"),
        ("a/b", "folder", None, "name_segment"),
        ("a\\b", "folder", None, "name_segment"),
        ("bad\x07name", "folder", None, "name_segment"),
        ("evil‮gnp.xlsx", "file", "a" * 64, "name_segment"),
        (unicodedata.normalize("NFD", "café.xlsx"), "file", "a" * 64, "name_segment"),
        ("", "folder", None, "name_segment"),
        ("folder-with-hash", "folder", "a" * 64, "content_by_kind"),
        ("file-without-hash", "file", None, "content_by_kind"),
        ("file-bad-hash", "file", "ABC", "sha256_sha256"),
    ],
)
def test_library_node_names_and_content_are_checked(
    s4, name: str, kind: str, sha256: str | None, constraint: str
) -> None:
    with s4["library"].begin() as c, pytest.raises(IntegrityError, match=constraint):
        _node(c, None, name, kind, sha256)


def test_library_acl_never_writes_without_read(s4) -> None:
    with s4["library"].begin() as c, pytest.raises(IntegrityError, match="read_implied"):
        n = _node(c, None, f"acl {new_suffix()}")
        c.execute(
            text(
                "INSERT INTO library_acl (node_id, principal_kind, principal_id, can_read, can_write) VALUES (:n, 'group', 'grp_x', false, true)"
            ),
            {"n": n},
        )


def test_s4_times_are_aware(s4) -> None:
    with s4["identity"].begin() as c:
        uid = new_user(c, "t")
        got = c.execute(text("SELECT created_at FROM users WHERE id = :u"), {"u": uid}).scalar_one()
    assert isinstance(got, dt.datetime) and got.tzinfo is not None

"""Shared PostgreSQL fixtures for the S1 tests.

The throwaway server is S3's ``pg_server`` fixture from ``test_audit.py`` (``initdb``/``pg_ctl``, Unix
socket only, ``fsync=off``; skipped with the reason when the binaries are missing or the environment
refuses PostgreSQL its shared memory, as in the default sandbox). On top of it:

``s1_db``      one database migrated to head for the session, with two login roles: ``s1_app`` (member
               of ``desk_app``) and ``s1_worker`` (member of ``desk_worker``).
``fresh_db``   an empty database per test (for migration up/down tests).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from test_audit import pg_server  # noqa: F401  (S3's throwaway PostgreSQL fixture, reused)


@dataclass(frozen=True)
class S1Db:
    socket_dir: str
    name: str

    def url(self, user: str = "postgres") -> str:
        return f"postgresql+psycopg://{user}@/{self.name}?host={self.socket_dir}"

    def conninfo(self, user: str = "postgres") -> str:
        return f"host={self.socket_dir} dbname={self.name} user={user}"


def _create_db(server, name: str) -> None:  # type: ignore[no-untyped-def]
    import psycopg

    with psycopg.connect(server.conninfo(), autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")


def _drop_db(server, name: str) -> None:  # type: ignore[no-untyped-def]
    import psycopg

    with psycopg.connect(server.conninfo(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def migrate(db: S1Db, target: str = "head") -> None:
    from alembic import command

    from desk.store.models import alembic_config

    command.upgrade(alembic_config(db.url()), target)


def downgrade(db: S1Db, target: str) -> None:
    from alembic import command

    from desk.store.models import alembic_config

    command.downgrade(alembic_config(db.url()), target)


@pytest.fixture(scope="session")
def s1_db(pg_server) -> Iterator[S1Db]:  # noqa: F811
    import psycopg

    name = f"s1_{uuid.uuid4().hex[:10]}"
    _create_db(pg_server, name)
    db = S1Db(pg_server.socket_dir, name)
    migrate(db)
    with psycopg.connect(pg_server.conninfo(), autocommit=True) as conn:
        for login, group in (("s1_app", "desk_app"), ("s1_worker", "desk_worker")):
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,)).fetchone():
                conn.execute(f"CREATE ROLE {login} LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE {group}")
    try:
        yield db
    finally:
        _drop_db(pg_server, name)


@pytest.fixture
def fresh_db(pg_server) -> Iterator[S1Db]:  # noqa: F811
    name = f"s1f_{uuid.uuid4().hex[:10]}"
    _create_db(pg_server, name)
    try:
        yield S1Db(pg_server.socket_dir, name)
    finally:
        _drop_db(pg_server, name)


@pytest.fixture(scope="session")
def engines(s1_db: S1Db) -> Iterator[dict[str, object]]:
    """SQLAlchemy engines for the owner (superuser), the app role and the worker role."""
    from sqlalchemy import create_engine

    made = {
        "owner": create_engine(s1_db.url(), pool_size=5),
        "app": create_engine(s1_db.url("s1_app"), pool_size=5),
        "worker": create_engine(s1_db.url("s1_worker"), pool_size=24, max_overflow=8),
    }
    try:
        yield made
    finally:
        for e in made.values():
            e.dispose()  # type: ignore[attr-defined]

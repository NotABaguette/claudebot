"""Alembic environment for the Desk database (S1).

Online only: the migrations run plpgsql and the S3 audit-chain DDL through the driver, which an offline
SQL script cannot reproduce faithfully. The URL comes from ``sqlalchemy.url`` (set by
``desk.store.models.alembic_config``) or ``DESK_DATABASE_URL``; a caller may also hand over an open
connection in ``config.attributes["connection"]``. Tables owned by other packages (S3's ``audit_chain``)
are left out of autogenerate.
"""

from __future__ import annotations

import os
from typing import Any

from alembic import context
from sqlalchemy import create_engine, pool

from desk.store.models import Base, alembic_include_object

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    url = config.get_main_option("sqlalchemy.url") or os.environ.get("DESK_DATABASE_URL")
    if not url:
        raise RuntimeError("set DESK_DATABASE_URL or sqlalchemy.url to run the Desk migrations")
    return url


def _run(connection: Any) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, include_object=alembic_include_object
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("the Desk migrations run online only (they execute plpgsql through the driver)")

given = config.attributes.get("connection")
if given is not None:
    _run(given)
else:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as conn:
        _run(conn)
    engine.dispose()

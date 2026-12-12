# ruff: noqa: E501  (SQL text)
"""Roles and the S3 audit chain.

Creates the two cluster roles the Desk service connects through (``desk_app``, ``desk_worker``; both
NOLOGIN, without BYPASSRLS), then applies S3's ``migrations/s3_audit_chain.sql`` exactly as committed
(S3 owns its content; the file's sha256 is pinned here so a later edit needs a new revision rather than
silently changing this one), and lets both roles append to the audit chain through S3's
``desk_audit_writer`` role.

Downgrade drops the audit chain objects. The cluster roles and their memberships are kept: they are shared
by every database on the cluster.

Revision ID: 0001_roles_and_audit_chain
Revises:
Create Date: 2026-12-12
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0001_roles_and_audit_chain"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S3_DDL = Path(__file__).resolve().parents[1] / "s3_audit_chain.sql"
S3_DDL_SHA256 = "eb606454b069408ec29d5d10b9e87b69707d83d9d0560073ef909eff30019e24"

ROLES = """
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['desk_app', 'desk_worker'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', r);
        ELSIF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r
                      AND (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)) THEN
            EXECUTE format('ALTER ROLE %I NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', r);
        END IF;
    END LOOP;
END $$;
"""


def _driver_sql(sql: str) -> None:
    """Run SQL text through psycopg as is (no bind-parameter or percent processing), in the migration's
    transaction."""
    with op.get_bind().connection.driver_connection.cursor() as cur:
        cur.execute(sql)


def upgrade() -> None:
    ddl = S3_DDL.read_bytes()
    if hashlib.sha256(ddl).hexdigest() != S3_DDL_SHA256:
        raise RuntimeError(
            "migrations/s3_audit_chain.sql changed since revision 0001 was written: add a new revision "
            "for the change instead of editing an applied one"
        )
    _driver_sql(ROLES)
    _driver_sql(ddl.decode("utf-8"))
    _driver_sql("GRANT desk_audit_writer TO desk_app, desk_worker;")


def downgrade() -> None:
    # Roles and role memberships are cluster-wide, shared with every database on the cluster: kept.
    _driver_sql(
        """
        DROP TABLE IF EXISTS audit_chain;
        DROP FUNCTION IF EXISTS audit_chain_check_link();
        DROP FUNCTION IF EXISTS audit_chain_reject_change();
        """
    )

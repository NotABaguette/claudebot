# ruff: noqa: E501  (SQL text)
"""The approval gate cannot be skipped by sending a change set back to validation and re-tiering it.

Under 0004 the worker could move a change set ``waiting_approval -> validating``, re-tier it to T0 (allowed
while validating) and take the T0 shortcut ``validating -> approved``, skipping approval. Now:

* ``waiting_approval -> validating`` only after a partial approval (contract C3: "partial: some cells
  rejected; the set narrows and re-validates"): no open change-approval decision for the set, and the
  latest closed one has outcome ``partial``.
* ``change_sets.tier_floor`` is the highest tier the set has ever had. ``change_sets_guard`` keeps it on
  every insert and tier change, for every caller, and refuses (for the worker) any later tier below it or
  back to NULL. Only the schema owner may write it directly.
* ``validating -> approved`` through the T0 shortcut is refused for any set whose floor is above T0 or
  that has ever had a change-approval decision.

Existing rows get ``tier_floor = tier``.

Revision ID: 0005_approval_gate
Revises: 0004_authz
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_approval_gate"
down_revision: str | None = "0004_authz"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_FUNCTIONS = """
CREATE OR REPLACE FUNCTION change_set_transition(p_change_set text, p_to text) RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    cs record;
    ok boolean;
BEGIN
    SELECT x.id, x.desk_id, x.state, x.tier, x.tier_floor, x.shadow, x.purpose INTO cs
        FROM {schema}.change_sets x
        WHERE x.id = p_change_set
          AND (x.desk_id = {schema}.desk_service_desk() OR x.desk_id IN (SELECT {schema}.desk_actor_desks()))
        FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown change set %', p_change_set USING ERRCODE = 'no_data_found';
    END IF;
    ok := CASE cs.state
        WHEN 'draft' THEN p_to = 'validating'
        WHEN 'validating' THEN p_to IN ('rejected_by_checks', 'waiting_approval', 'shadow', 'approved')
        WHEN 'waiting_approval' THEN p_to IN ('approved', 'validating')
        WHEN 'approved' THEN p_to = 'applying'
        WHEN 'applying' THEN p_to IN ('applied', 'stale', 'failed')
        WHEN 'applied' THEN p_to = 'reverted'
        ELSE false
    END;
    IF NOT coalesce(ok, false) THEN
        RAISE EXCEPTION 'change set %: % -> % is not an allowed transition', cs.id, cs.state, p_to
            USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'waiting_approval' AND (cs.shadow OR cs.tier IS NULL) THEN
        RAISE EXCEPTION 'change set %: waiting_approval needs a tier and a non-shadow change set', cs.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'shadow' AND NOT cs.shadow THEN
        RAISE EXCEPTION 'change set %: not a shadow change set', cs.id USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'approved' AND cs.state = 'validating'
       AND NOT coalesce(cs.tier = 'T0' AND NOT cs.shadow AND cs.purpose = 'normal', false) THEN
        RAISE EXCEPTION 'change set %: only a T0 change set skips approval', cs.id USING ERRCODE = 'check_violation';
    END IF;
    -- The T0 shortcut is for sets that were never above T0 and never went to people.
    IF p_to = 'approved' AND cs.state = 'validating' AND (
           coalesce(cs.tier_floor, 'T0') <> 'T0'
           OR EXISTS (SELECT 1 FROM {schema}.decisions d
                      WHERE d.desk_id = cs.desk_id AND d.change_set_id = cs.id AND d.kind = 'change_approval')) THEN
        RAISE EXCEPTION 'change set %: a change set that was ever above T0 or sent for approval never skips approval',
            cs.id USING ERRCODE = 'check_violation';
    END IF;
    -- Back to validating only after a partial approval (C3: some cells rejected, the set narrows and
    -- re-validates): no open change approval, and the latest closed one has outcome partial.
    IF p_to = 'validating' AND cs.state = 'waiting_approval' AND (
           EXISTS (SELECT 1 FROM {schema}.decisions d
                   WHERE d.desk_id = cs.desk_id AND d.change_set_id = cs.id AND d.kind = 'change_approval'
                     AND d.status = 'open')
           OR coalesce((SELECT d.resolution ->> 'outcome' FROM {schema}.decisions d
                        WHERE d.desk_id = cs.desk_id AND d.change_set_id = cs.id AND d.kind = 'change_approval'
                          AND d.status = 'decided'
                        ORDER BY d.decided_at DESC, d.id DESC LIMIT 1), '') <> 'partial') THEN
        RAISE EXCEPTION 'change set %: back to validating only after its change approval closed as partial', cs.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'approved' AND cs.state = 'waiting_approval' AND NOT EXISTS (
        SELECT 1 FROM {schema}.decisions d
        WHERE d.desk_id = cs.desk_id AND d.change_set_id = cs.id AND d.kind = 'change_approval'
          AND d.status = 'decided' AND d.resolution ->> 'outcome' = 'approved') THEN
        RAISE EXCEPTION 'change set %: approval needs its change-approval decision closed as approved', cs.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'applying' AND cs.shadow THEN
        RAISE EXCEPTION 'change set %: shadow change sets are never applied', cs.id USING ERRCODE = 'check_violation';
    END IF;
    UPDATE {schema}.change_sets SET state = p_to, updated_at = now() WHERE id = cs.id;
    RETURN p_to;
END $$;

CREATE OR REPLACE FUNCTION change_sets_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    k text := {schema}.desk_caller_kind();
BEGIN
    -- tier_floor: the highest tier ever assigned ('T0' < 'T1' < 'T2' < 'T3' compares as text). Kept by
    -- this trigger for every caller; only the owner may set it directly.
    IF TG_OP <> 'DELETE' THEN
        IF k <> 'owner' THEN
            NEW.tier_floor := CASE WHEN TG_OP = 'UPDATE' THEN OLD.tier_floor END;
        END IF;
        IF NEW.tier IS NOT NULL THEN
            NEW.tier_floor := greatest(NEW.tier_floor, NEW.tier);
        END IF;
    END IF;
    IF k = 'owner' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    IF k = 'app' THEN
        RAISE EXCEPTION 'the app writes no change sets (state moves through change_set_transition())'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'change sets are never deleted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.state NOT IN ('draft', 'validating') THEN
            RAISE EXCEPTION 'change set %: a change set starts as draft or validating, not %', NEW.id, NEW.state
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.state IS DISTINCT FROM OLD.state THEN
        RAISE EXCEPTION 'change set %: state moves only through change_set_transition()', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.purpose IS DISTINCT FROM OLD.purpose OR NEW.shadow IS DISTINCT FROM OLD.shadow THEN
        RAISE EXCEPTION 'change set %: purpose and shadow are fixed at proposal', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.tier IS DISTINCT FROM OLD.tier AND OLD.tier_floor IS NOT NULL
       AND (NEW.tier IS NULL OR NEW.tier < OLD.tier_floor) THEN
        RAISE EXCEPTION 'change set %: the tier never goes below the highest tier it has had (%)', OLD.id,
            OLD.tier_floor USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.tier IS DISTINCT FROM OLD.tier AND OLD.state NOT IN ('draft', 'validating') THEN
        RAISE EXCEPTION 'change set %: the tier is fixed once validation has finished', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
"""

# The 0004 bodies, restored on downgrade.
FUNCTIONS_0004 = """
CREATE OR REPLACE FUNCTION change_set_transition(p_change_set text, p_to text) RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    cs record;
    ok boolean;
BEGIN
    SELECT x.id, x.desk_id, x.state, x.tier, x.shadow, x.purpose INTO cs
        FROM {schema}.change_sets x
        WHERE x.id = p_change_set
          AND (x.desk_id = {schema}.desk_service_desk() OR x.desk_id IN (SELECT {schema}.desk_actor_desks()))
        FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown change set %', p_change_set USING ERRCODE = 'no_data_found';
    END IF;
    ok := CASE cs.state
        WHEN 'draft' THEN p_to = 'validating'
        WHEN 'validating' THEN p_to IN ('rejected_by_checks', 'waiting_approval', 'shadow', 'approved')
        WHEN 'waiting_approval' THEN p_to IN ('approved', 'validating')
        WHEN 'approved' THEN p_to = 'applying'
        WHEN 'applying' THEN p_to IN ('applied', 'stale', 'failed')
        WHEN 'applied' THEN p_to = 'reverted'
        ELSE false
    END;
    IF NOT coalesce(ok, false) THEN
        RAISE EXCEPTION 'change set %: % -> % is not an allowed transition', cs.id, cs.state, p_to
            USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'waiting_approval' AND (cs.shadow OR cs.tier IS NULL) THEN
        RAISE EXCEPTION 'change set %: waiting_approval needs a tier and a non-shadow change set', cs.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'shadow' AND NOT cs.shadow THEN
        RAISE EXCEPTION 'change set %: not a shadow change set', cs.id USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'approved' AND cs.state = 'validating'
       AND NOT coalesce(cs.tier = 'T0' AND NOT cs.shadow AND cs.purpose = 'normal', false) THEN
        RAISE EXCEPTION 'change set %: only a T0 change set skips approval', cs.id USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'approved' AND cs.state = 'waiting_approval' AND NOT EXISTS (
        SELECT 1 FROM {schema}.decisions d
        WHERE d.desk_id = cs.desk_id AND d.change_set_id = cs.id AND d.kind = 'change_approval'
          AND d.status = 'decided' AND d.resolution ->> 'outcome' = 'approved') THEN
        RAISE EXCEPTION 'change set %: approval needs its change-approval decision closed as approved', cs.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF p_to = 'applying' AND cs.shadow THEN
        RAISE EXCEPTION 'change set %: shadow change sets are never applied', cs.id USING ERRCODE = 'check_violation';
    END IF;
    UPDATE {schema}.change_sets SET state = p_to, updated_at = now() WHERE id = cs.id;
    RETURN p_to;
END $$;

CREATE OR REPLACE FUNCTION change_sets_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    k text := {schema}.desk_caller_kind();
BEGIN
    IF k = 'owner' THEN
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    IF k = 'app' THEN
        RAISE EXCEPTION 'the app writes no change sets (state moves through change_set_transition())'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'change sets are never deleted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.state NOT IN ('draft', 'validating') THEN
            RAISE EXCEPTION 'change set %: a change set starts as draft or validating, not %', NEW.id, NEW.state
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.state IS DISTINCT FROM OLD.state THEN
        RAISE EXCEPTION 'change set %: state moves only through change_set_transition()', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.purpose IS DISTINCT FROM OLD.purpose OR NEW.shadow IS DISTINCT FROM OLD.shadow THEN
        RAISE EXCEPTION 'change set %: purpose and shadow are fixed at proposal', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.tier IS DISTINCT FROM OLD.tier AND OLD.state NOT IN ('draft', 'validating') THEN
        RAISE EXCEPTION 'change set %: the tier is fixed once validation has finished', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;
"""


def _driver_sql(sql: str) -> None:
    with op.get_bind().connection.driver_connection.cursor() as cur:
        cur.execute(sql)


def _schema() -> str:
    schema = op.get_bind().exec_driver_sql("SELECT current_schema()").scalar_one()
    return '"' + schema.replace('"', '""') + '"'


def upgrade() -> None:
    op.add_column("change_sets", sa.Column("tier_floor", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_change_sets_tier_floor_domain"),
        "change_sets",
        "tier_floor IS NULL OR tier_floor IN ('T0', 'T1', 'T2', 'T3')",
    )
    op.execute("UPDATE change_sets SET tier_floor = tier WHERE tier IS NOT NULL")
    _driver_sql(NEW_FUNCTIONS.replace("{schema}", _schema()))


def downgrade() -> None:
    _driver_sql(FUNCTIONS_0004.replace("{schema}", _schema()))
    op.drop_constraint(op.f("ck_change_sets_tier_floor_domain"), "change_sets", type_="check")
    op.drop_column("change_sets", "tier_floor")

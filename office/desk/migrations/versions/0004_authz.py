# ruff: noqa: E501  (SQL text)
"""Authorization inside the database: who may close decisions, move change sets, approve and enqueue.

0003 scoped every row to the acting user's desks, but inside a desk any member could write most columns.
This revision closes that, so ``desk_app`` cannot do the following even with hand-written SQL:

* **Decisions** (C3). ``desk_app`` may UPDATE only ``delegated_to_id`` (and ``updated_at``), on open
  decisions. A decision closes only through SECURITY DEFINER functions:
  - ``decision_close_approval(id)`` for change approvals: counts the valid approvals (approver role recorded
    by the trigger, separation of duties re-checked against the change set, typed figure for T3) against
    the tier: at least ``approvals_required`` and at least 1; T3 at least 2 unless single-approver mode;
    one from a ``second_approver`` when ``second_approver_required``. Any valid reject wins, then partial.
    On ``approved`` it moves the change set ``waiting_approval -> approved``. Callable by the app (any member
    of the desk: the authority is in the approvals) and by the worker scoped to the desk.
  - ``decision_resolve(id, option_id, value, note)`` for every other kind, with the roles of
    ``desk_decision_resolver_roles(kind)``: model confirmation and drift: owner (DESIGN: the owner confirms
    the model); finding ruling, disputed reading, filing ambiguity: owner, approver, second approver;
    question and shadow disagreement: any role. Never a change approval.
  - ``decision_cancel(id, note)``: owner only.
  Trigger ``decisions_guard`` (SECURITY INVOKER, so it sees the real caller) refuses, from ``desk_app``,
  any change but delegation and every INSERT/DELETE; from ``desk_worker``, a decision born closed, closing
  a change approval directly, and changing kind, desk, change set, tier or any approval requirement
  (``approvals_required``, ``second_approver_required``, ``requires_typed_figure``, ``key_figure_expected``,
  ``single_approver_mode``, ``policy``); from both, any change to a closed decision.
* **Change sets** (C1-C4). ``desk_app`` has no INSERT or UPDATE on ``change_sets`` (proposals come from the
  pipeline; a person's revert is a job). State moves only through ``change_set_transition(id, to)``
  (worker, scoped to its desk; also called by ``decision_close_approval``), along the contract graph
  ``draft -> validating -> (rejected_by_checks | waiting_approval | shadow) -> approved -> applying ->
  (applied | stale | failed); applied -> reverted`` plus ``waiting_approval -> validating`` (a partial
  approval narrows the set and re-validates, C3) and ``validating -> approved`` for T0 only (applied, then
  sampled). ``-> approved`` from ``waiting_approval`` needs the change set's change-approval decision
  decided with outcome ``approved``; ``-> waiting_approval`` needs a tier and a non-shadow set; ``-> shadow``
  a shadow set. Trigger ``change_sets_guard`` refuses direct state changes, a change set born past
  ``validating``, changes of ``purpose`` or ``shadow``, and tier changes once validation has finished.
* **Review-state and pipeline tables** (formerly writable by any member): ``desk_app`` keeps SELECT and
  gets only these writes, each with a role policy:
  - ``employees``: UPDATE (``stopped``, ``stopped_reason``) by owner or AI supervisor (stop/resume staff).
  - ``model_rules``: UPDATE (``status``, ``reviewed_by_id``, ``reviewed_at``) by the owner, as themself
    (model confirmation is the owner's; a rejected rule would lower tiers).
  - ``findings``: no INSERT (findings come from the pipeline and from AI employees through MCP
    ``open_finding``; the contract's ``Finding.source`` has no person value, so a person-made row could only
    pose as a pipeline finding); UPDATE (``status``, ``ruling``, ``closed_at``) by owner, approver or second
    approver (ruling on a finding).
  - read only for the app: ``files``, ``file_versions``, ``workbook_models``, ``model_versions``,
    ``extractions``, ``extraction_fields``, ``change_sets``, ``change_ops``, ``impact_reports``,
    ``check_results``, ``human_changes``, ``aliases``, ``shadow_comparisons``, ``eval_examples``: each is
    pipeline output (indexing, onboarding, extraction, validation, checker, capture, shadow, learning) whose
    forgery would feed tiering or evidence. ``desk_folders`` and ``autonomy_levels`` stay owner-only (0003).
  - ``desks``: the owner may UPDATE only ``name``, ``description``, ``thresholds``, ``settings`` (not
    ``single_approver``, which the server computes, nor quotas, state, Forge or library accounts).
  - ``desk_members``: no INSERT or UPDATE; roles are added only by ``desk_grant_role(desk, kind, principal,
    role, display_name)``: by an owner, never to themself or to a directory group of their own session.
    Owners may still DELETE members (removing approvers cannot create single-approver mode: that flag is
    the server's and each decision's ``single_approver_mode`` is fixed at creation).
* **Approvals.** The insert policy and trigger ``approvals_enforce`` require the acting user to hold
  ``approver`` or ``second_approver`` on the desk, or ``owner`` when the decision is in single-approver
  mode (``desk_approver_role``). Someone who holds ``owner`` never approves outside single-approver mode,
  even with an approver role too. The trigger records the role (``approvals.approver_role``) and the
  membership row that granted it (``approvals.approver_group``: the session group, or NULL for the user's
  own row), and copies ``single_approver_mode`` from the decision. ``decision_close_approval`` counts an
  approval only if that same row still exists and the approver has not become an owner since, so a
  removed or demoted approver no longer counts (removal from a directory group outside the desk cannot be
  seen by the database). ``typed_figure_ok`` is not insertable by the app: it is set
  by ``decision_approve(id, verdict, typed_figure, cell_verdicts, comment)``, which compares the typed
  figure with the hidden expected one.
* **Jobs.** ``desk_app`` may INSERT only ``desk_id, kind, payload, priority, dedupe_key, run_after`` (never
  state, attempts, max_attempts, lease, claim, heartbeat or error columns), only kinds in
  ``desk_person_job_kinds()`` (the one list of person-startable jobs, from the API routes that start work:
  ``workbook.onboard`` onboardWorkbook, ``change_set.revert`` revertChangeSet, ``decision.acted``
  actOnDecision follow-up, ``folder.index`` attachFolder), priority 5 or lower in urgency (>= 5),
  ``run_after`` between now and one day ahead (a person can neither jump the queue nor park a job to
  suppress it), and a ``dedupe_key`` only of the form ``<kind>:<acting user>:...``, so a person cannot
  occupy a key the server uses (server keys never start with ``<kind>:<Keycloak subject>:``). Workers re-check authority from the database; the payload
  carries ids, never authority.

``desk_caller_kind()`` tells the invoker triggers who is calling: ``app`` (member of ``desk_app``),
``worker`` (member of ``desk_worker``), or ``owner`` (a superuser or any other role, which includes the
SECURITY DEFINER functions above, running as the schema owner). The schema owner must therefore never be a
member of ``desk_app`` or ``desk_worker``.

Revision ID: 0004_authz
Revises: 0003_rls
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_authz"
down_revision: str | None = "0003_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MEMBER = "desk_id IN (SELECT desk_actor_desks())"

# GENERIC tables of 0003 (member read and write) whose app writes this revision replaces. desk_folders and
# autonomy_levels were already owner-only in 0003 and are left alone.
REVIEWED = (
    "employees", "files", "file_versions", "workbook_models", "model_versions", "model_rules", "extractions",
    "extraction_fields", "change_sets", "change_ops", "impact_reports", "check_results", "findings",
    "human_changes", "aliases", "shadow_comparisons", "eval_examples",
)  # fmt: skip


def _has_role(roles: Sequence[str]) -> str:
    arr = ", ".join(f"'{r}'" for r in roles)
    return f"desk_actor_has_role(desk_id, ARRAY[{arr}])"


# table -> (insert columns, insert check, update columns, update USING, update WITH CHECK). None means no
# policy (and no privilege) for that command. Every expression includes desk membership, through
# desk_actor_has_role or MEMBER.
APP_WRITES: dict[str, tuple[str | None, str | None, str | None, str | None, str | None]] = {
    "employees": (
        None,
        None,
        "stopped, stopped_reason",
        _has_role(("owner", "ai_supervisor")),
        _has_role(("owner", "ai_supervisor")),
    ),
    "model_rules": (
        None,
        None,
        "status, reviewed_by_id, reviewed_at",
        _has_role(("owner",)),
        f"{_has_role(('owner',))} AND reviewed_by_id = desk_actor()",
    ),
    # No INSERT: findings come from the pipeline and from AI employees (MCP open_finding); the contract's
    # Finding.source has no person value, so a person-made row could only pose as a pipeline finding.
    "findings": (
        None,
        None,
        "status, ruling, closed_at",
        _has_role(("owner", "approver", "second_approver")),
        _has_role(("owner", "approver", "second_approver")),
    ),
}

FUNCTIONS = """
-- Who is calling, for the invoker triggers: 'app', 'worker' or 'owner' (superuser, schema owner, and the
-- SECURITY DEFINER functions, which run as the schema owner). Not SECURITY DEFINER on purpose.
CREATE FUNCTION desk_caller_kind() RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT coalesce((
        SELECT CASE
            WHEN r.rolsuper THEN 'owner'
            WHEN pg_has_role(current_user, 'desk_app', 'MEMBER') THEN 'app'
            WHEN pg_has_role(current_user, 'desk_worker', 'MEMBER') THEN 'worker'
            ELSE 'owner'
        END FROM pg_roles r WHERE r.rolname = current_user), 'app')
$$;

-- The one list of job kinds a person may start through the app (from the API routes that start work).
CREATE FUNCTION desk_person_job_kinds() RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog, pg_temp AS $$
    SELECT ARRAY['workbook.onboard', 'change_set.revert', 'decision.acted', 'folder.index']::text[]
$$;

-- Roles that may resolve a decision of a kind by hand. A change approval is never resolved by hand.
CREATE FUNCTION desk_decision_resolver_roles(p_kind text) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog, pg_temp AS $$
    SELECT CASE p_kind
        WHEN 'model_confirmation' THEN ARRAY['owner']
        WHEN 'model_drift' THEN ARRAY['owner']
        WHEN 'finding_ruling' THEN ARRAY['owner', 'approver', 'second_approver']
        WHEN 'disputed_reading' THEN ARRAY['owner', 'approver', 'second_approver']
        WHEN 'filing_ambiguity' THEN ARRAY['owner', 'approver', 'second_approver']
        WHEN 'question' THEN ARRAY['owner', 'approver', 'second_approver', 'member', 'ai_supervisor']
        WHEN 'shadow_disagreement' THEN ARRAY['owner', 'approver', 'second_approver', 'member', 'ai_supervisor']
        ELSE ARRAY[]::text[]
    END
$$;

-- The role the acting user approves a decision with: second_approver, approver, or owner on a
-- single-approver decision; NULL when not eligible. An owner never approves outside single-approver mode,
-- even if they also hold an approver role (defence against an owner granting themself one).
CREATE FUNCTION desk_approver_role(p_desk text, p_decision text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
    WITH s AS (
        SELECT EXISTS (SELECT 1 FROM {schema}.decisions d
                       WHERE d.id = p_decision AND d.desk_id = p_desk AND d.single_approver_mode) AS single,
               {schema}.desk_actor_has_role(p_desk, ARRAY['owner']) AS owner)
    SELECT CASE
        WHEN s.owner AND NOT s.single THEN NULL
        WHEN {schema}.desk_actor_has_role(p_desk, ARRAY['second_approver']) THEN 'second_approver'
        WHEN {schema}.desk_actor_has_role(p_desk, ARRAY['approver']) THEN 'approver'
        WHEN s.owner AND s.single THEN 'owner'
    END FROM s
$$;

-- The only way the app adds a role: an owner of the desk, never to themself or to a directory group of
-- their own session (a group they belong to but that is not in their token cannot be seen here).
CREATE FUNCTION desk_grant_role(p_desk text, p_kind text, p_principal text, p_role text,
                                p_display_name text DEFAULT NULL) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    actor text := {schema}.desk_actor();
BEGIN
    IF actor IS NULL OR NOT {schema}.desk_actor_has_role(p_desk, ARRAY['owner']) THEN
        RAISE EXCEPTION 'only a desk owner grants roles' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (p_kind = 'user' AND p_principal = actor)
       OR (p_kind = 'group' AND p_principal = ANY ({schema}.desk_actor_groups())) THEN
        RAISE EXCEPTION 'nobody grants a role to themself or to a group they are in'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    INSERT INTO {schema}.desk_members (desk_id, principal_kind, principal_id, role, display_name, added_by_id)
    VALUES (p_desk, p_kind, p_principal, p_role, p_display_name, actor)
    ON CONFLICT DO NOTHING;
    RETURN FOUND;
END $$;

CREATE FUNCTION desk_actor_may_approve(p_desk text, p_decision text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
    SELECT {schema}.desk_approver_role(p_desk, p_decision) IS NOT NULL
$$;

CREATE OR REPLACE FUNCTION approvals_enforce() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    d     record;
    cs    record;
    actor text := {schema}.desk_actor();
    r_role text;
    grp   text;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'approvals are insert-only: % refused', TG_OP USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT x.desk_id, x.kind, x.status, x.change_set_id, x.single_approver_mode INTO d
        FROM {schema}.decisions x WHERE x.id = NEW.decision_id;
    IF NOT FOUND OR d.desk_id <> NEW.desk_id THEN
        RAISE EXCEPTION 'approval for unknown decision %', NEW.decision_id USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF d.kind <> 'change_approval' THEN
        RAISE EXCEPTION 'decision % is not a change approval', NEW.decision_id USING ERRCODE = 'check_violation';
    END IF;
    IF d.status <> 'open' THEN
        RAISE EXCEPTION 'decision % is not open', NEW.decision_id USING ERRCODE = 'check_violation';
    END IF;
    SELECT x.maker_id, x.on_behalf_of_id, x.instruction_by INTO cs
        FROM {schema}.change_sets x WHERE x.id = d.change_set_id AND x.desk_id = NEW.desk_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'decision % has no change set', NEW.decision_id USING ERRCODE = 'foreign_key_violation';
    END IF;
    -- Never trust these from the caller: copy them from the stored change set and decision.
    NEW.change_set_id        := d.change_set_id;
    NEW.maker_id             := cs.maker_id;
    NEW.on_behalf_of_id      := cs.on_behalf_of_id;
    NEW.instruction_by       := cs.instruction_by;
    NEW.single_approver_mode := d.single_approver_mode;
    IF NEW.approver_id = cs.maker_id OR NEW.approver_id = cs.on_behalf_of_id OR cs.instruction_by ? NEW.approver_id THEN
        RAISE EXCEPTION 'separation of duties: % made, asked for or instructed change set % and may not approve it',
            NEW.approver_id, d.change_set_id USING ERRCODE = 'check_violation';
    END IF;
    -- The approver role. With an acting user (the app, or decision_approve): that user, directly or through
    -- a directory group of the session. Without one (only the schema owner can insert then): the
    -- approver's direct membership.
    IF actor IS NOT NULL THEN
        IF NEW.approver_id IS DISTINCT FROM actor THEN
            RAISE EXCEPTION 'an approval is recorded only for the acting user' USING ERRCODE = 'insufficient_privilege';
        END IF;
        r_role := {schema}.desk_approver_role(NEW.desk_id, NEW.decision_id);
        -- Which membership row grants it: the user's own, else a group of the session (re-checked at close).
        IF r_role IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM {schema}.desk_members m
            WHERE m.desk_id = NEW.desk_id AND m.principal_kind = 'user' AND m.principal_id = actor AND m.role = r_role) THEN
            SELECT min(m.principal_id) INTO grp FROM {schema}.desk_members m
                WHERE m.desk_id = NEW.desk_id AND m.principal_kind = 'group' AND m.role = r_role
                  AND m.principal_id = ANY ({schema}.desk_actor_groups());
        END IF;
    ELSE
        SELECT CASE
                   WHEN bool_or(m.role = 'owner') AND NOT d.single_approver_mode THEN NULL
                   WHEN bool_or(m.role = 'second_approver') THEN 'second_approver'
                   WHEN bool_or(m.role = 'approver') THEN 'approver'
                   WHEN bool_or(m.role = 'owner') AND d.single_approver_mode THEN 'owner'
               END INTO r_role
            FROM {schema}.desk_members m
            WHERE m.desk_id = NEW.desk_id AND m.principal_kind = 'user' AND m.principal_id = NEW.approver_id;
    END IF;
    IF r_role IS NULL THEN
        RAISE EXCEPTION 'approver role required: % is not an approver or second approver of desk % (an owner approves only in single-approver mode)',
            NEW.approver_id, NEW.desk_id USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.approver_role  := r_role;
    NEW.approver_group := grp;
    RETURN NEW;
END $$;

-- An approval by the acting user, with the typed key figure checked here (the only way typed_figure_ok is
-- set for the app).
CREATE FUNCTION decision_approve(p_decision text, p_verdict text, p_typed_figure numeric DEFAULT NULL,
                                 p_cell_verdicts jsonb DEFAULT '[]'::jsonb, p_comment text DEFAULT NULL)
RETURNS bigint
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    actor  text := {schema}.desk_actor();
    d      record;
    ok     boolean;
    new_id bigint;
BEGIN
    IF actor IS NULL THEN
        RAISE EXCEPTION 'decision_approve needs an acting user' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT x.desk_id, x.change_set_id, x.tier, x.requires_typed_figure, x.key_figure_expected INTO d
        FROM {schema}.decisions x
        WHERE x.id = p_decision AND x.desk_id IN (SELECT {schema}.desk_actor_desks());
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown decision %', p_decision USING ERRCODE = 'no_data_found';
    END IF;
    IF d.requires_typed_figure OR d.tier = 'T3' THEN
        ok := coalesce(p_typed_figure IS NOT NULL AND d.key_figure_expected = p_typed_figure, false);
    END IF;
    INSERT INTO {schema}.approvals (desk_id, decision_id, change_set_id, approver_id, verdict, typed_figure_ok,
                                    cell_verdicts, comment)
    VALUES (d.desk_id, p_decision, d.change_set_id, actor, p_verdict, ok, coalesce(p_cell_verdicts, '[]'::jsonb),
            p_comment)
    RETURNING id INTO new_id;
    RETURN new_id;
END $$;

-- Change set state, along the contract graph, with the approval gate.
CREATE FUNCTION change_set_transition(p_change_set text, p_to text) RETURNS text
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

-- Close a change-approval decision from its valid approvals.
CREATE FUNCTION decision_close_approval(p_decision text) RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    actor       text := {schema}.desk_actor();
    d           record;
    cs          record;
    need        integer;
    need_figure boolean;
    n_ok        integer;
    has_second  boolean;
    any_reject  boolean;
    any_partial boolean;
    outcome     text;
BEGIN
    SELECT x.id, x.desk_id, x.kind, x.status, x.tier, x.change_set_id, x.approvals_required,
           x.second_approver_required, x.requires_typed_figure, x.single_approver_mode INTO d
        FROM {schema}.decisions x
        WHERE x.id = p_decision
          AND ((actor IS NOT NULL AND x.desk_id IN (SELECT {schema}.desk_actor_desks()))
               OR (actor IS NULL AND x.desk_id = {schema}.desk_service_desk()))
        FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown decision %', p_decision USING ERRCODE = 'no_data_found';
    END IF;
    IF d.kind <> 'change_approval' THEN
        RAISE EXCEPTION 'decision % is not a change approval: use decision_resolve()', d.id USING ERRCODE = 'check_violation';
    END IF;
    IF d.status <> 'open' THEN
        RAISE EXCEPTION 'decision % is not open', d.id USING ERRCODE = 'check_violation';
    END IF;
    SELECT x.maker_id, x.on_behalf_of_id, x.instruction_by INTO cs
        FROM {schema}.change_sets x WHERE x.id = d.change_set_id AND x.desk_id = d.desk_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'decision % has no change set', d.id USING ERRCODE = 'foreign_key_violation';
    END IF;
    need_figure := d.requires_typed_figure OR d.tier = 'T3';
    need := greatest(d.approvals_required, 1,
                     CASE WHEN d.tier = 'T3' AND NOT d.single_approver_mode THEN 2 ELSE 1 END);
    SELECT count(*) FILTER (WHERE a.verdict = 'approve' AND (NOT need_figure OR a.typed_figure_ok IS TRUE)),
           coalesce(bool_or(a.verdict = 'approve' AND a.approver_role = 'second_approver'
                            AND (NOT need_figure OR a.typed_figure_ok IS TRUE)), false),
           coalesce(bool_or(a.verdict = 'reject'), false),
           coalesce(bool_or(a.verdict = 'partial'), false)
        INTO n_ok, has_second, any_reject, any_partial
        FROM {schema}.approvals a
        WHERE a.decision_id = d.id AND a.desk_id = d.desk_id
          AND a.approver_role IS NOT NULL
          AND (a.approver_role <> 'owner' OR d.single_approver_mode)
          AND a.approver_id <> cs.maker_id
          AND a.approver_id IS DISTINCT FROM cs.on_behalf_of_id
          AND NOT (coalesce(cs.instruction_by, '[]'::jsonb) ? a.approver_id)
          -- Still holds the role, through the same membership row (user, or the recorded group).
          AND EXISTS (
              SELECT 1 FROM {schema}.desk_members m
              WHERE m.desk_id = a.desk_id AND m.role = a.approver_role
                AND ((a.approver_group IS NULL AND m.principal_kind = 'user' AND m.principal_id = a.approver_id)
                     OR (a.approver_group IS NOT NULL AND m.principal_kind = 'group'
                         AND m.principal_id = a.approver_group)))
          -- Has not become an owner since (an owner approves only in single-approver mode).
          AND (d.single_approver_mode OR NOT EXISTS (
              SELECT 1 FROM {schema}.desk_members o
              WHERE o.desk_id = a.desk_id AND o.role = 'owner' AND o.principal_kind = 'user'
                AND o.principal_id = a.approver_id));
    IF any_reject THEN
        outcome := 'rejected';
    ELSIF any_partial THEN
        outcome := 'partial';
    ELSIF n_ok >= need AND (has_second OR NOT d.second_approver_required OR d.single_approver_mode) THEN
        outcome := 'approved';
    ELSE
        RAISE EXCEPTION 'decision %: not enough valid approvals (% of %, second approver required: %, given: %)',
            d.id, n_ok, need, d.second_approver_required AND NOT d.single_approver_mode, has_second
            USING ERRCODE = 'check_violation';
    END IF;
    UPDATE {schema}.decisions
        SET status = 'decided', decided_at = now(), updated_at = now(),
            resolution = jsonb_build_object('outcome', outcome, 'valid_approvals', n_ok, 'required', need,
                                            'closed_by', coalesce(actor, 'service'), 'at', now())
        WHERE id = d.id;
    IF outcome = 'approved' THEN
        PERFORM {schema}.change_set_transition(d.change_set_id, 'approved');
    END IF;
    RETURN outcome;
END $$;

-- Resolve a decision that is not a change approval, as the acting user with a role for its kind.
CREATE FUNCTION decision_resolve(p_decision text, p_option_id text DEFAULT NULL, p_value text DEFAULT NULL,
                                 p_note text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    actor text := {schema}.desk_actor();
    d     record;
BEGIN
    IF actor IS NULL THEN
        RAISE EXCEPTION 'decision_resolve needs an acting user' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT x.id, x.desk_id, x.kind, x.status, x.options INTO d
        FROM {schema}.decisions x
        WHERE x.id = p_decision AND x.desk_id IN (SELECT {schema}.desk_actor_desks())
        FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown decision %', p_decision USING ERRCODE = 'no_data_found';
    END IF;
    IF d.kind = 'change_approval' THEN
        RAISE EXCEPTION 'decision % is a change approval: it closes only from approvals (decision_close_approval)', d.id
            USING ERRCODE = 'check_violation';
    END IF;
    IF d.status <> 'open' THEN
        RAISE EXCEPTION 'decision % is not open', d.id USING ERRCODE = 'check_violation';
    END IF;
    IF NOT {schema}.desk_actor_has_role(d.desk_id, {schema}.desk_decision_resolver_roles(d.kind)) THEN
        RAISE EXCEPTION 'resolving a % decision needs one of the roles %', d.kind, {schema}.desk_decision_resolver_roles(d.kind)
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF p_option_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM jsonb_array_elements(d.options) o WHERE o ->> 'id' = p_option_id) THEN
        RAISE EXCEPTION 'decision %: unknown option %', d.id, p_option_id USING ERRCODE = 'check_violation';
    END IF;
    UPDATE {schema}.decisions
        SET status = 'decided', decided_at = now(), updated_at = now(),
            resolution = jsonb_strip_nulls(jsonb_build_object(
                'option_id', p_option_id, 'value', p_value, 'note', p_note,
                'by', jsonb_build_object('kind', 'person', 'id', actor), 'at', now()))
        WHERE id = d.id;
END $$;

-- Cancel an open decision: the desk owner only.
CREATE FUNCTION decision_cancel(p_decision text, p_note text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    actor text := {schema}.desk_actor();
    d     record;
BEGIN
    IF actor IS NULL THEN
        RAISE EXCEPTION 'decision_cancel needs an acting user' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT x.id, x.desk_id, x.status INTO d
        FROM {schema}.decisions x
        WHERE x.id = p_decision AND x.desk_id IN (SELECT {schema}.desk_actor_desks())
        FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown decision %', p_decision USING ERRCODE = 'no_data_found';
    END IF;
    IF NOT {schema}.desk_actor_has_role(d.desk_id, ARRAY['owner']) THEN
        RAISE EXCEPTION 'only a desk owner cancels a decision' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF d.status <> 'open' THEN
        RAISE EXCEPTION 'decision % is not open', d.id USING ERRCODE = 'check_violation';
    END IF;
    UPDATE {schema}.decisions
        SET status = 'cancelled', decided_at = now(), updated_at = now(),
            resolution = jsonb_strip_nulls(jsonb_build_object(
                'cancelled', true, 'note', p_note,
                'by', jsonb_build_object('kind', 'person', 'id', actor), 'at', now()))
        WHERE id = d.id;
END $$;

-- SECURITY INVOKER: sees the real caller (desk_caller_kind).
CREATE FUNCTION decisions_guard() RETURNS trigger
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
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'decisions are never deleted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF k = 'app' THEN
            RAISE EXCEPTION 'the app creates no decisions' USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.status <> 'open' OR NEW.decided_at IS NOT NULL OR NEW.resolution IS NOT NULL THEN
            RAISE EXCEPTION 'decision %: a decision is created open, without a resolution', NEW.id
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'open' THEN
        RAISE EXCEPTION 'decision % is closed and final', OLD.id USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.kind IS DISTINCT FROM OLD.kind OR NEW.desk_id IS DISTINCT FROM OLD.desk_id
       OR NEW.change_set_id IS DISTINCT FROM OLD.change_set_id OR NEW.tier IS DISTINCT FROM OLD.tier
       OR NEW.approvals_required IS DISTINCT FROM OLD.approvals_required
       OR NEW.second_approver_required IS DISTINCT FROM OLD.second_approver_required
       OR NEW.requires_typed_figure IS DISTINCT FROM OLD.requires_typed_figure
       OR NEW.key_figure_expected IS DISTINCT FROM OLD.key_figure_expected
       OR NEW.single_approver_mode IS DISTINCT FROM OLD.single_approver_mode
       OR NEW.policy IS DISTINCT FROM OLD.policy THEN
        RAISE EXCEPTION 'decision %: kind, desk, change set, tier and approval requirements are fixed at creation', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF k = 'app' THEN
        IF (to_jsonb(NEW) - ARRAY['delegated_to_id', 'updated_at'])
           IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['delegated_to_id', 'updated_at']) THEN
            RAISE EXCEPTION 'decision %: the app changes only the delegate; decisions close through decision_close_approval(), decision_resolve() or decision_cancel()', OLD.id
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    ELSIF NEW.status = 'decided' AND OLD.kind = 'change_approval' THEN
        RAISE EXCEPTION 'decision %: a change approval closes only through decision_close_approval()', OLD.id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

-- SECURITY INVOKER: sees the real caller (desk_caller_kind).
CREATE FUNCTION change_sets_guard() RETURNS trigger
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

CREATE TRIGGER decisions_guard BEFORE INSERT OR UPDATE OR DELETE ON decisions
    FOR EACH ROW EXECUTE FUNCTION decisions_guard();
CREATE TRIGGER change_sets_guard BEFORE INSERT OR UPDATE OR DELETE ON change_sets
    FOR EACH ROW EXECUTE FUNCTION change_sets_guard();

REVOKE ALL ON FUNCTION desk_caller_kind(), desk_person_job_kinds(), desk_decision_resolver_roles(text),
    desk_approver_role(text, text), desk_actor_may_approve(text, text),
    decision_approve(text, text, numeric, jsonb, text), change_set_transition(text, text),
    decision_close_approval(text), decision_resolve(text, text, text, text), decision_cancel(text, text),
    decisions_guard(), change_sets_guard(), desk_grant_role(text, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk_caller_kind(), desk_person_job_kinds(), decision_close_approval(text)
    TO desk_app, desk_worker;
GRANT EXECUTE ON FUNCTION desk_actor_may_approve(text, text), decision_approve(text, text, numeric, jsonb, text),
    decision_resolve(text, text, text, text), decision_cancel(text, text),
    desk_grant_role(text, text, text, text, text) TO desk_app;
GRANT EXECUTE ON FUNCTION change_set_transition(text, text) TO desk_worker;
"""

FUNCTION_SIGNATURES = (
    "desk_grant_role(text, text, text, text, text)",
    "change_sets_guard()",
    "decisions_guard()",
    "decision_cancel(text, text)",
    "decision_resolve(text, text, text, text)",
    "decision_close_approval(text)",
    "change_set_transition(text, text)",
    "decision_approve(text, text, numeric, jsonb, text)",
    "desk_actor_may_approve(text, text)",
    "desk_approver_role(text, text)",
    "desk_decision_resolver_roles(text)",
    "desk_person_job_kinds()",
    "desk_caller_kind()",
)

# The 0003 body of approvals_enforce, restored on downgrade.
APPROVALS_ENFORCE_0003 = """
CREATE OR REPLACE FUNCTION approvals_enforce() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE
    d  record;
    cs record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'approvals are insert-only: % refused', TG_OP USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT x.desk_id, x.kind, x.status, x.change_set_id INTO d FROM {schema}.decisions x WHERE x.id = NEW.decision_id;
    IF NOT FOUND OR d.desk_id <> NEW.desk_id THEN
        RAISE EXCEPTION 'approval for unknown decision %', NEW.decision_id USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF d.kind <> 'change_approval' THEN
        RAISE EXCEPTION 'decision % is not a change approval', NEW.decision_id USING ERRCODE = 'check_violation';
    END IF;
    IF d.status <> 'open' THEN
        RAISE EXCEPTION 'decision % is not open', NEW.decision_id USING ERRCODE = 'check_violation';
    END IF;
    SELECT x.maker_id, x.on_behalf_of_id, x.instruction_by INTO cs
        FROM {schema}.change_sets x WHERE x.id = d.change_set_id AND x.desk_id = NEW.desk_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'decision % has no change set', NEW.decision_id USING ERRCODE = 'foreign_key_violation';
    END IF;
    -- Never trust these from the caller: copy them from the stored change set.
    NEW.change_set_id   := d.change_set_id;
    NEW.maker_id        := cs.maker_id;
    NEW.on_behalf_of_id := cs.on_behalf_of_id;
    NEW.instruction_by  := cs.instruction_by;
    IF NEW.approver_id = cs.maker_id OR NEW.approver_id = cs.on_behalf_of_id OR cs.instruction_by ? NEW.approver_id THEN
        RAISE EXCEPTION 'separation of duties: % made, asked for or instructed change set % and may not approve it',
            NEW.approver_id, d.change_set_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def _policy(table: str, name: str, cmd: str, using: str | None, check: str | None) -> str:
    sql = f"CREATE POLICY {table}_{name} ON {table} AS PERMISSIVE FOR {cmd} TO desk_app"
    if using is not None:
        sql += f" USING ({using})"
    if check is not None:
        sql += f" WITH CHECK ({check})"
    return sql + ";"


def _upgrade_sql() -> str:
    out: list[str] = []

    # Review-state and pipeline tables: replace the member-wide writes with explicit ones.
    for t in REVIEWED:
        out.append(f"DROP POLICY {t}_app_insert ON {t};")
        out.append(f"DROP POLICY {t}_app_update ON {t};")
        out.append(f"REVOKE INSERT, UPDATE ON {t} FROM desk_app;")
        ins_cols, ins_check, upd_cols, upd_using, upd_check = APP_WRITES.get(t, (None,) * 5)
        if ins_check is not None:
            out.append(f"GRANT INSERT ({ins_cols}) ON {t} TO desk_app;")
            out.append(_policy(t, "app_insert", "INSERT", None, ins_check))
        if upd_check is not None:
            out.append(f"GRANT UPDATE ({upd_cols}) ON {t} TO desk_app;")
            out.append(_policy(t, "app_update", "UPDATE", upd_using, upd_check))

    # desks: the owner edits presentation and thresholds only.
    out.append("REVOKE UPDATE ON desks FROM desk_app;")
    out.append("GRANT UPDATE (name, description, thresholds, settings, updated_at) ON desks TO desk_app;")

    # decisions: the app only delegates; everything else through the functions.
    out.append("REVOKE UPDATE ON decisions FROM desk_app;")
    out.append("GRANT UPDATE (delegated_to_id, updated_at) ON decisions TO desk_app;")

    # approvals: no typed_figure_ok, single_approver_mode or approver_role from the app; approver role required.
    out.append("REVOKE INSERT ON approvals FROM desk_app;")
    out.append(
        "GRANT INSERT (desk_id, decision_id, change_set_id, approver_id, verdict, cell_verdicts, comment, "
        "delegated_from_id, maker_id, on_behalf_of_id, instruction_by) ON approvals TO desk_app;"
    )
    out.append("DROP POLICY approvals_app_insert ON approvals;")
    out.append(
        _policy(
            "approvals",
            "app_insert",
            "INSERT",
            None,
            f"{MEMBER} AND approver_id = desk_actor() AND desk_actor_may_approve(desk_id, decision_id)",
        )
    )

    # jobs: person-startable kinds only, and never the worker's columns.
    out.append("REVOKE INSERT ON jobs FROM desk_app;")
    out.append("GRANT INSERT (desk_id, kind, payload, priority, dedupe_key, run_after) ON jobs TO desk_app;")
    out.append("DROP POLICY jobs_app_insert ON jobs;")
    out.append(
        _policy(
            "jobs",
            "app_insert",
            "INSERT",
            None,
            f"{MEMBER} AND kind = ANY (desk_person_job_kinds()) AND state = 'queued' AND attempts = 0 "
            "AND claimed_by IS NULL AND lease_until IS NULL AND heartbeat_at IS NULL AND finished_at IS NULL "
            "AND priority >= 5 AND run_after >= now() AND run_after <= now() + interval '1 day' "
            "AND (dedupe_key IS NULL OR starts_with(dedupe_key, kind || ':' || desk_actor() || ':'))",
        )
    )

    # desk_members: roles are added only through desk_grant_role(); owners may still remove members.
    out.append("REVOKE INSERT, UPDATE ON desk_members FROM desk_app;")
    out.append("DROP POLICY desk_members_app_insert ON desk_members;")
    out.append("DROP POLICY desk_members_app_update ON desk_members;")
    return "\n".join(out)


def _downgrade_sql() -> str:
    """Back to exactly the 0003 privileges and policies."""
    out: list[str] = []
    for t in REVIEWED:
        out.append(f"DROP POLICY IF EXISTS {t}_app_insert ON {t};")
        out.append(f"DROP POLICY IF EXISTS {t}_app_update ON {t};")
        out.append(f"REVOKE INSERT, UPDATE ON {t} FROM desk_app;")
        out.append(f"GRANT INSERT, UPDATE ON {t} TO desk_app;")
        out.append(_policy(t, "app_insert", "INSERT", None, MEMBER))
        out.append(_policy(t, "app_update", "UPDATE", MEMBER, MEMBER))
    out.append("REVOKE UPDATE ON desks FROM desk_app;")
    out.append("GRANT UPDATE ON desks TO desk_app;")
    out.append("REVOKE UPDATE ON decisions FROM desk_app;")
    out.append("GRANT UPDATE ON decisions TO desk_app;")
    out.append("REVOKE INSERT ON approvals FROM desk_app;")
    out.append("GRANT INSERT ON approvals TO desk_app;")
    out.append("DROP POLICY approvals_app_insert ON approvals;")
    out.append(_policy("approvals", "app_insert", "INSERT", None, f"{MEMBER} AND approver_id = desk_actor()"))
    out.append("REVOKE INSERT ON jobs FROM desk_app;")
    out.append("GRANT INSERT ON jobs TO desk_app;")
    out.append("DROP POLICY jobs_app_insert ON jobs;")
    out.append(_policy("jobs", "app_insert", "INSERT", None, MEMBER))
    owner = "desk_actor_has_role(desk_id, ARRAY['owner'])"
    out.append("GRANT INSERT, UPDATE ON desk_members TO desk_app;")
    out.append(_policy("desk_members", "app_insert", "INSERT", None, owner))
    out.append(_policy("desk_members", "app_update", "UPDATE", owner, owner))
    out.append("DROP TRIGGER IF EXISTS change_sets_guard ON change_sets;")
    out.append("DROP TRIGGER IF EXISTS decisions_guard ON decisions;")
    out.append(APPROVALS_ENFORCE_0003)
    out += [f"DROP FUNCTION IF EXISTS {f};" for f in FUNCTION_SIGNATURES]
    return "\n".join(out)


def _driver_sql(sql: str) -> None:
    with op.get_bind().connection.driver_connection.cursor() as cur:
        cur.execute(sql)


def _schema() -> str:
    schema = op.get_bind().exec_driver_sql("SELECT current_schema()").scalar_one()
    return '"' + schema.replace('"', '""') + '"'


def upgrade() -> None:
    op.add_column("approvals", sa.Column("approver_role", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_approvals_approver_role_domain"),
        "approvals",
        "approver_role IS NULL OR approver_role IN ('approver', 'second_approver', 'owner')",
    )
    op.add_column("approvals", sa.Column("approver_group", sa.Text(), nullable=True))
    schema = _schema()
    _driver_sql(FUNCTIONS.replace("{schema}", schema))
    _driver_sql(_upgrade_sql().replace("{schema}", schema))


def downgrade() -> None:
    schema = _schema()
    _driver_sql(_downgrade_sql().replace("{schema}", schema))
    op.drop_constraint(op.f("ck_approvals_approver_role_domain"), "approvals", type_="check")
    op.drop_column("approvals", "approver_role")
    op.drop_column("approvals", "approver_group")

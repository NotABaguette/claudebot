# ruff: noqa: E501  (SQL text)
"""Row-level security by desk membership, role privileges, and the database-side rules.

* Every S1 table gets ROW LEVEL SECURITY. Policies:
  - ``desk_app`` (the API acting for a person): a row is visible and writable only when its desk is one of
    the acting user's desks (``desk_actor_desks()``: direct membership or through a directory group from
    the session). No acting user, no rows.
  - ``desk_worker`` (pipeline workers): desk data only for the one desk set by ``as_service`` (GUC
    ``desk.service_desk``); every queue job (the queue spans desks); the Forge registry.
  - Neither role owns a table, so neither can disable or bypass the policies; ``row_security = off``
    makes their queries fail instead of returning unfiltered rows.
* Role-sensitive rules: only a desk owner changes its members or its desk row; a desk is created through
  ``desk_create()`` (the creator becomes its owner); the app may record an approval only as the acting
  user; canaries and mutation runs are invisible to the app; the T3 key figure is not readable by the app
  (column privilege) and is compared only by ``decision_figure_matches()``.
* Separation of duties (contract security rule 8): trigger ``approvals_enforce`` copies the change set's
  maker, on-behalf-of person and instruction givers onto each approval and refuses an approval by any of
  them (the CHECK ``separation_of_duties`` from 0002 refuses it again); approvals are insert-only; a change
  set's maker, on-behalf-of person, instructions and desk never change after proposal.

Revision ID: 0003_rls
Revises: 0002_core_schema
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_rls"
down_revision: str | None = "0002_core_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of the table list at this revision (migrations never import the live models).
TABLES = (
    "desks", "desk_members", "desk_folders", "forge_instances", "employees", "files", "file_versions",
    "workbook_models", "model_versions", "model_rules", "extractions", "extraction_fields", "change_sets",
    "change_ops", "impact_reports", "check_results", "decisions", "approvals", "findings", "human_changes",
    "aliases", "autonomy_levels", "shadow_comparisons", "eval_examples", "mutation_runs", "canaries", "jobs",
)  # fmt: skip
SPECIAL = {
    "desks",
    "desk_members",
    "forge_instances",
    "approvals",
    "decisions",
    "canaries",
    "mutation_runs",
    "jobs",
}
APP_DELETE = {"desk_folders"}  # detaching a folder; nothing else is deleted by the app
# Desk settings a person changes only as the desk's owner (folders; autonomy promotion). Members read them.
OWNER_WRITE = {"desk_folders", "autonomy_levels"}
GENERIC = tuple(t for t in TABLES if t not in SPECIAL)

MEMBER = "{col} IN (SELECT desk_actor_desks())"
SCOPE = "{col} = desk_service_desk()"

FUNCTIONS = """
CREATE FUNCTION desk_actor() RETURNS text
LANGUAGE sql STABLE PARALLEL SAFE SET search_path = pg_catalog, pg_temp AS $$
    SELECT nullif(current_setting('desk.actor_id', true), '')
$$;

CREATE FUNCTION desk_actor_groups() RETURNS text[]
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, pg_temp AS $$
DECLARE raw text := nullif(current_setting('desk.actor_groups', true), '');
BEGIN
    IF raw IS NULL THEN
        RETURN '{}'::text[];
    END IF;
    RETURN ARRAY(SELECT jsonb_array_elements_text(raw::jsonb));
EXCEPTION WHEN others THEN
    RETURN '{}'::text[];  -- malformed group list: no groups (fail closed)
END $$;

CREATE FUNCTION desk_service_desk() RETURNS text
LANGUAGE sql STABLE PARALLEL SAFE SET search_path = pg_catalog, pg_temp AS $$
    SELECT nullif(current_setting('desk.service_desk', true), '')
$$;

-- SECURITY DEFINER: reads desk_members without its own policies (no recursion); returns only the acting
-- user's desks.
CREATE FUNCTION desk_actor_desks() RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
    SELECT DISTINCT m.desk_id FROM {schema}.desk_members m
    WHERE {schema}.desk_actor() IS NOT NULL
      AND ((m.principal_kind = 'user' AND m.principal_id = {schema}.desk_actor())
           OR (m.principal_kind = 'group' AND m.principal_id = ANY ({schema}.desk_actor_groups())))
$$;

CREATE FUNCTION desk_actor_has_role(p_desk text, p_roles text[]) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
    SELECT {schema}.desk_actor() IS NOT NULL AND EXISTS (
        SELECT 1 FROM {schema}.desk_members m
        WHERE m.desk_id = p_desk AND m.role = ANY (p_roles)
          AND ((m.principal_kind = 'user' AND m.principal_id = {schema}.desk_actor())
               OR (m.principal_kind = 'group' AND m.principal_id = ANY ({schema}.desk_actor_groups()))))
$$;

-- Anyone signed in may create a desk; the acting user becomes its owner. The only way the app inserts a desk.
CREATE FUNCTION desk_create(p_id text, p_name text, p_description text DEFAULT NULL) RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
DECLARE actor text := {schema}.desk_actor();
BEGIN
    IF actor IS NULL THEN
        RAISE EXCEPTION 'desk_create needs an acting user' USING ERRCODE = 'insufficient_privilege';
    END IF;
    INSERT INTO {schema}.desks (id, name, description, state, created_by_kind, created_by_id, single_approver)
    VALUES (p_id, p_name, p_description, 'provisioning', 'user', actor, true);
    INSERT INTO {schema}.desk_members (desk_id, principal_kind, principal_id, role, added_by_id)
    VALUES (p_id, 'user', actor, 'owner', actor);
    RETURN p_id;
END $$;

-- Compares a typed T3 key figure with the stored one without revealing it; NULL when the decision is not
-- visible to the acting user or has no figure.
CREATE FUNCTION decision_figure_matches(p_decision text, p_typed numeric) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
    SELECT d.key_figure_expected = p_typed FROM {schema}.decisions d
    WHERE d.id = p_decision AND d.key_figure_expected IS NOT NULL
      AND d.desk_id IN (SELECT {schema}.desk_actor_desks())
$$;

-- Ids of open decisions due for escalation, across desks, for the escalation job (no decision content).
CREATE FUNCTION desk_due_escalations(p_limit integer) RETURNS TABLE (desk_id text, decision_id text, escalate_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = {schema}, pg_catalog, pg_temp AS $$
    SELECT d.desk_id, d.id, d.escalate_at FROM {schema}.decisions d
    WHERE d.status = 'open' AND d.escalate_at <= now()
    ORDER BY d.escalate_at, d.id LIMIT least(greatest(p_limit, 0), 1000)
$$;

CREATE FUNCTION approvals_enforce() RETURNS trigger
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

CREATE FUNCTION change_sets_identity_frozen() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.desk_id IS DISTINCT FROM OLD.desk_id OR NEW.maker_kind IS DISTINCT FROM OLD.maker_kind
       OR NEW.maker_id IS DISTINCT FROM OLD.maker_id OR NEW.on_behalf_of_id IS DISTINCT FROM OLD.on_behalf_of_id
       OR NEW.instructions IS DISTINCT FROM OLD.instructions THEN
        RAISE EXCEPTION 'change set %: desk, maker, on_behalf_of and instructions are fixed at proposal', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER approvals_enforce BEFORE INSERT OR UPDATE OR DELETE ON approvals
    FOR EACH ROW EXECUTE FUNCTION approvals_enforce();
CREATE TRIGGER approvals_no_truncate BEFORE TRUNCATE ON approvals
    FOR EACH STATEMENT EXECUTE FUNCTION approvals_enforce();
CREATE TRIGGER change_sets_identity_frozen BEFORE UPDATE ON change_sets
    FOR EACH ROW EXECUTE FUNCTION change_sets_identity_frozen();

REVOKE ALL ON FUNCTION desk_actor(), desk_actor_groups(), desk_service_desk(), desk_actor_desks(),
    desk_actor_has_role(text, text[]), desk_create(text, text, text), decision_figure_matches(text, numeric),
    desk_due_escalations(integer), approvals_enforce(), change_sets_identity_frozen() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION desk_actor(), desk_actor_groups(), desk_service_desk(), desk_actor_desks(),
    desk_actor_has_role(text, text[]) TO desk_app, desk_worker;
GRANT EXECUTE ON FUNCTION desk_create(text, text, text), decision_figure_matches(text, numeric) TO desk_app;
GRANT EXECUTE ON FUNCTION desk_due_escalations(integer) TO desk_worker;
"""

FUNCTION_SIGNATURES = (
    "approvals_enforce()",
    "change_sets_identity_frozen()",
    "decision_figure_matches(text, numeric)",
    "desk_due_escalations(integer)",
    "desk_create(text, text, text)",
    "desk_actor_has_role(text, text[])",
    "desk_actor_desks()",
    "desk_service_desk()",
    "desk_actor_groups()",
    "desk_actor()",
)


def _policy(table: str, name: str, cmd: str, role: str, using: str | None, check: str | None) -> str:
    sql = f"CREATE POLICY {table}_{name} ON {table} AS PERMISSIVE FOR {cmd} TO {role}"
    if using is not None:
        sql += f" USING ({using})"
    if check is not None:
        sql += f" WITH CHECK ({check})"
    return sql + ";"


def _rls_sql(decision_columns: Sequence[str]) -> str:
    out: list[str] = []
    for t in TABLES:
        out.append(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;")
        out.append(f"REVOKE ALL ON {t} FROM PUBLIC, desk_app, desk_worker;")

    # Generic tenant tables.
    for t in GENERIC:
        m, s = MEMBER.format(col="desk_id"), SCOPE.format(col="desk_id")
        w = "desk_actor_has_role(desk_id, ARRAY['owner'])" if t in OWNER_WRITE else m
        app_privs = "SELECT, INSERT, UPDATE" + (", DELETE" if t in APP_DELETE else "")
        out.append(f"GRANT {app_privs} ON {t} TO desk_app;")
        out.append(f"GRANT SELECT, INSERT, UPDATE ON {t} TO desk_worker;")
        out.append(_policy(t, "app_select", "SELECT", "desk_app", m, None))
        out.append(_policy(t, "app_insert", "INSERT", "desk_app", None, w))
        out.append(_policy(t, "app_update", "UPDATE", "desk_app", w, w))
        if t in APP_DELETE:
            out.append(_policy(t, "app_delete", "DELETE", "desk_app", w, None))
        out.append(_policy(t, "worker_all", "ALL", "desk_worker", s, s))

    # desks: id is the desk id. Created only through desk_create(); updated only by an owner.
    m, s = MEMBER.format(col="id"), SCOPE.format(col="id")
    owner = "desk_actor_has_role(id, ARRAY['owner'])"
    out.append("GRANT SELECT, UPDATE ON desks TO desk_app;")
    out.append("GRANT SELECT, INSERT, UPDATE ON desks TO desk_worker;")
    out.append(_policy("desks", "app_select", "SELECT", "desk_app", m, None))
    out.append(_policy("desks", "app_update", "UPDATE", "desk_app", owner, owner))
    out.append(_policy("desks", "worker_all", "ALL", "desk_worker", s, s))

    # desk_members: every member sees the desk's roles; only owners change them.
    m, s = MEMBER.format(col="desk_id"), SCOPE.format(col="desk_id")
    owner = "desk_actor_has_role(desk_id, ARRAY['owner'])"
    out.append("GRANT SELECT, INSERT, UPDATE, DELETE ON desk_members TO desk_app, desk_worker;")
    out.append(_policy("desk_members", "app_select", "SELECT", "desk_app", m, None))
    out.append(_policy("desk_members", "app_insert", "INSERT", "desk_app", None, owner))
    out.append(_policy("desk_members", "app_update", "UPDATE", "desk_app", owner, owner))
    out.append(_policy("desk_members", "app_delete", "DELETE", "desk_app", owner, None))
    out.append(_policy("desk_members", "worker_all", "ALL", "desk_worker", s, s))

    # forge_instances: cross-desk registry, written by workers only.
    out.append("GRANT SELECT ON forge_instances TO desk_app;")
    out.append("GRANT SELECT, INSERT, UPDATE ON forge_instances TO desk_worker;")
    out.append(
        _policy(
            "forge_instances",
            "app_select",
            "SELECT",
            "desk_app",
            "id IN (SELECT d.forge_instance_id FROM desks d WHERE d.forge_instance_id IS NOT NULL)",
            None,
        )
    )
    out.append(_policy("forge_instances", "worker_all", "ALL", "desk_worker", "true", "true"))

    # approvals: insert-only, by the acting user for themself; workers only read.
    out.append("GRANT SELECT, INSERT ON approvals TO desk_app;")
    out.append("GRANT SELECT ON approvals TO desk_worker;")
    out.append(_policy("approvals", "app_select", "SELECT", "desk_app", m, None))
    out.append(
        _policy("approvals", "app_insert", "INSERT", "desk_app", None, f"{m} AND approver_id = desk_actor()")
    )
    out.append(_policy("approvals", "worker_select", "SELECT", "desk_worker", s, None))

    # decisions: the app reads every column but the expected key figure.
    cols = ", ".join(c for c in decision_columns if c != "key_figure_expected")
    out.append(f"GRANT SELECT ({cols}) ON decisions TO desk_app;")
    out.append("GRANT UPDATE ON decisions TO desk_app;")
    out.append("GRANT SELECT, INSERT, UPDATE ON decisions TO desk_worker;")
    out.append(_policy("decisions", "app_select", "SELECT", "desk_app", m, None))
    out.append(_policy("decisions", "app_update", "UPDATE", "desk_app", m, m))
    out.append(_policy("decisions", "worker_all", "ALL", "desk_worker", s, s))

    # canaries and mutation runs: never visible to the app.
    for t in ("canaries", "mutation_runs"):
        out.append(f"GRANT SELECT, INSERT, UPDATE ON {t} TO desk_worker;")
        out.append(_policy(t, "worker_all", "ALL", "desk_worker", s, s))

    # jobs: the app may enqueue and watch its desks' jobs; workers run every job.
    out.append("GRANT SELECT, INSERT ON jobs TO desk_app;")
    out.append("GRANT SELECT, INSERT, UPDATE, DELETE ON jobs TO desk_worker;")
    out.append(_policy("jobs", "app_select", "SELECT", "desk_app", m, None))
    out.append(_policy("jobs", "app_insert", "INSERT", "desk_app", None, m))
    out.append(_policy("jobs", "worker_all", "ALL", "desk_worker", "true", "true"))

    out.append("GRANT USAGE ON ALL SEQUENCES IN SCHEMA {schema} TO desk_app, desk_worker;")
    return "\n".join(out)


def _driver_sql(sql: str) -> None:
    with op.get_bind().connection.driver_connection.cursor() as cur:
        cur.execute(sql)


def _schema() -> str:
    schema = op.get_bind().exec_driver_sql("SELECT current_schema()").scalar_one()
    return '"' + schema.replace('"', '""') + '"'


def upgrade() -> None:
    schema = _schema()
    decision_columns = [
        r[0]
        for r in op.get_bind().exec_driver_sql(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'decisions' ORDER BY ordinal_position"
        )
    ]
    _driver_sql(FUNCTIONS.replace("{schema}", schema))
    _driver_sql(_rls_sql(decision_columns).replace("{schema}", schema))


def downgrade() -> None:
    schema = _schema()
    out = [
        "DROP TRIGGER IF EXISTS change_sets_identity_frozen ON change_sets;",
        "DROP TRIGGER IF EXISTS approvals_no_truncate ON approvals;",
        "DROP TRIGGER IF EXISTS approvals_enforce ON approvals;",
    ]
    rows = op.get_bind().exec_driver_sql(
        "SELECT policyname, tablename FROM pg_policies WHERE schemaname = current_schema()"
    )
    out += [f'DROP POLICY "{p}" ON "{t}";' for p, t in rows if t in TABLES]
    for t in TABLES:
        out.append(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY;")
        out.append(f"REVOKE ALL ON {t} FROM desk_app, desk_worker;")
    out.append(f"REVOKE USAGE ON ALL SEQUENCES IN SCHEMA {schema} FROM desk_app, desk_worker;")
    out += [f"DROP FUNCTION IF EXISTS {f};" for f in FUNCTION_SIGNATURES]
    _driver_sql("\n".join(out))

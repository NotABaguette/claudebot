"""S1 database schema: SQLAlchemy 2 models for every Desk table, plus the session helpers that tell
PostgreSQL who is acting.

Tenancy
    The desk is the tenant. Every table carries ``desk_id`` (``desks`` carries it as its own ``id``) and
    PostgreSQL row-level security admits a row only when the acting user is a member of its desk, directly
    or through a directory group. The policies, roles, functions and triggers are created by the Alembic
    migrations in ``office/desk/migrations/`` (``0003_rls``); this module only declares tables.

    Two exceptions, both by design: ``forge_instances`` is the cross-desk registry of Forge instances (an app
    session sees only instances hosting one of its desks; only the worker role writes it), and
    ``jobs.desk_id`` may be NULL because ``interfaces.Job.desk_id`` allows desk-less maintenance jobs (an
    app session never sees those). S3's ``audit_chain`` is one global hash chain owned by S3.

Roles (created by migration ``0001``; cluster-wide, ``NOLOGIN``; production login roles are granted one)
    ``desk_app``     the Desk API acting for a signed-in person. Sees and writes only the acting user's desks.
    ``desk_worker``  pipeline workers. Sees every queue job; for desk data it sees only the one desk it is
                     processing (``as_service``). Never sees anything when no desk is set.
    Neither role owns a table, has ``BYPASSRLS`` or can switch row security off.

    Migration ``0006_one_package`` (S4, the one-package edition) adds three more, also ``NOLOGIN``:
    ``desk_identity``  the identity backend (users, password hashes, sessions, groups, external links).
                       The only role that can read ``users.password_hash`` or ``user_sessions``.
    ``desk_library``   the built-in library backend (``library_*``: nodes, versions, locks, ACL).
    ``desk_ops``       the instance admin's lists and health: feedback triage, client errors, usage,
                       ``system_state``, and job states without payloads.
    ``desk_app`` and ``desk_worker`` get nothing on identity and library tables. S4's desk-scoped tables
    (``work_items``, ``checkouts``, ``employee_tokens``, ``desk_secrets``) have row-level security by desk
    like S1. People are ``usr_`` subject ids that never change; approvals and the audit chain store them.

Identity
    The acting user comes from the authenticated session (A1 sets it from the verified OpenID Connect token;
    group paths from the token's group claim). It is never taken from bot input. ``acting_as`` and
    ``set_actor`` set it with ``set_config(..., is_local => true)`` so it lives for one transaction only and
    can never leak to the next borrower of a pooled connection. With no actor set, an app session sees
    nothing (fail closed).

Conventions
    Contract ids keep their prefixes (``dsk_``, ``cs_`` ...), enforced by a CHECK on every id column. Money
    and every exact number is ``NUMERIC`` (never a float type); times are ``timestamptz``. Allowed values of
    status and kind columns are taken from ``desk.types`` so the database and the wire agree. Rows that point
    at a row of another table point with ``(desk_id, id)`` so a reference can never cross desks.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any, get_args

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, deferred, mapped_column

from desk import types as T

# ---------------------------------------------------------------------------
# Value domains, from the contracts
# ---------------------------------------------------------------------------

ID_BODY = r"[0-9A-Za-z][0-9A-Za-z_-]{0,63}"
_PRINCIPAL_RE = re.compile(r"^[^\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]{1,256}$")
_DESK_RE = re.compile(rf"^dsk_{ID_BODY}$")


def _values(src: type[Enum] | Any) -> tuple[str, ...]:
    """Allowed values of an enum class or of a ``Literal`` annotation."""
    if isinstance(src, type) and issubclass(src, Enum):
        return tuple(str(m.value) for m in src)
    return tuple(str(v) for v in get_args(src))


def _field(model: type[T.Contract], name: str) -> tuple[str, ...]:
    ann = model.model_fields[name].annotation
    args = get_args(ann)
    # Optional[Literal[...]] -> pick the Literal
    for a in args:
        if get_args(a) and all(isinstance(v, str) for v in get_args(a)):
            return _values(a)
    return _values(ann)


DESK_STATES = _field(T.Desk, "state")
DESK_ROLES = _values(T.DeskRole)
PRINCIPAL_KINDS = _values(T.PrincipalKind)
ACTOR_KINDS = _values(T.ActorKind)
AI_ROLES = _values(T.AiRole)
MODEL_ALIASES = _values(T.ModelAlias)
FOLDER_ACCESS = _field(T.DeskFolder, "access")
FOLDER_KINDS = _field(T.DeskFolder, "kind")
ITEM_STATUSES = _values(T.ItemStatus)
TIERS = _values(T.Tier)
CHANGE_SET_STATES = _values(T.ChangeSetState)
CHANGE_SET_PURPOSES = _field(T.ChangeSet, "purpose")
DECISION_KINDS = _values(T.DecisionKind)
DECISION_STATUSES = _field(T.Decision, "status")
APPROVAL_VERDICTS = _field(T.Approval, "verdict")
FINDING_SOURCES = _field(T.Finding, "source")
FINDING_SEVERITIES = _field(T.Finding, "severity")
FINDING_STATUSES = _field(T.Finding, "status")
EXTRACTION_DOC_TYPES = _field(T.Extraction, "doc_type")
EXTRACTION_STATUSES = _field(T.Extraction, "status")
FIELD_STATUSES = _field(T.ExtractedField, "status")
AUTONOMY_LEVELS = _values(T.AutonomyLevel)
SHADOW_MATCHES = _field(T.ShadowComparison, "match")
EVAL_SOURCES = _field(T.EvalExample, "source")
EVAL_STRENGTHS = _field(T.EvalExample, "strength")
EVAL_TASKS = _field(T.EvalExample, "task")
MODEL_CLASSIFICATIONS = ("rows_only", "additive", "structural")
WORKBOOK_STATES = ("onboarding", "awaiting_confirmation", "active", "drift_hold", "read_only_for_ai")
JOB_STATES = ("queued", "running", "parked", "done", "failed", "dead")
JOB_ACTIVE_STATES = ("queued", "running", "parked")
CANARY_OUTCOMES = ("pending", "caught", "missed")
# Desk roles an approval counts under (``owner`` only on a single-approver decision; migration 0004_authz).
APPROVER_ROLES = ("approver", "second_approver", "owner")

# ---------------------------------------------------------------------------
# Base and constraint helpers
# ---------------------------------------------------------------------------

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _q(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def one_of(column: str, values: Iterable[str], *, nullable: bool = False) -> CheckConstraint:
    allowed = ", ".join(_q(v) for v in values)
    expr = f"{column} IN ({allowed})"
    if nullable:
        expr = f"{column} IS NULL OR {expr}"
    return CheckConstraint(expr, name=f"{column}_domain")


def prefixed(column: str, prefix: str) -> CheckConstraint:
    """CHECK that a column holds a contract id with the given prefix (NULL passes)."""
    return CheckConstraint(f"{column} ~ '^{prefix}_{ID_BODY}$'", name=f"{column}_prefix")


def principal_ref(column: str) -> CheckConstraint:
    """CHECK for a Keycloak subject id or group path (contract ``PrincipalRef``): 1-256 characters, no
    C0/C1 control and no bidi control character."""
    return CheckConstraint(
        # PostgreSQL caps a regex repetition count at 255, hence char_length for the bound.
        f"char_length({column}) BETWEEN 1 AND 256 "
        f"AND {column} ~ '^[^\\x01-\\x1f\\x7f-\\x9f\\u202a-\\u202e\\u2066-\\u2069]+$'",
        name=f"{column}_principal",
    )


def sha256_col(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} ~ '^[0-9a-f]{{64}}$'", name=f"{column}_sha256")


def in_desk(cols: Sequence[str], target: str, *, name: str | None = None) -> ForeignKeyConstraint:
    """Composite foreign key ``(desk_id, <col>) -> <target>(desk_id, id)``: a reference within one desk."""
    return ForeignKeyConstraint(
        ["desk_id", *cols], [f"{target}.desk_id", f"{target}.id"], name=name, ondelete="RESTRICT"
    )


def _now() -> Any:
    return text("now()")


def TS(*, nullable: bool = False, default_now: bool = False) -> Any:
    kw: dict[str, Any] = {"nullable": nullable}
    if default_now:
        kw["server_default"] = _now()
    return mapped_column(DateTime(timezone=True), **kw)


def DeskFK() -> Any:
    return mapped_column(Text, ForeignKey("desks.id", ondelete="RESTRICT"), nullable=False)


MONEY = Numeric  # unconstrained NUMERIC: exact, any precision; DecimalStr round-trips without loss

# ---------------------------------------------------------------------------
# Desks, people, folders, Forge, AI employees
# ---------------------------------------------------------------------------


class ForgeInstance(Base):
    """Registry of Forge instances (cross-desk). ``fgi_`` ids."""

    __tablename__ = "forge_instances"
    __table_args__ = (prefixed("id", "fgi"), one_of("state", ("active", "draining", "retired")))

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'"))
    max_desks: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class DeskRow(Base):
    """A desk (contract ``Desk``). Thresholds, settings, quotas and library account names are stored as
    their contract documents; roles, folders, autonomy and AI employees have their own tables."""

    __tablename__ = "desks"
    __table_args__ = (
        prefixed("id", "dsk"),
        one_of("state", DESK_STATES),
        one_of("created_by_kind", PRINCIPAL_KINDS),
        principal_ref("created_by_id"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="name_length"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    created_by_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'user'"))
    created_by_id: Mapped[str] = mapped_column(Text, nullable=False)
    single_approver: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    forge_instance_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("forge_instances.id", ondelete="RESTRICT")
    )
    forge_team_id: Mapped[str | None] = mapped_column(Text)
    forge_trigger_id: Mapped[str | None] = mapped_column(Text)
    thresholds: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    quotas: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    library_accounts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class DeskMember(Base):
    """A role on a desk given to a user or a directory group (contract ``RoleAssignment``)."""

    __tablename__ = "desk_members"
    __table_args__ = (
        one_of("principal_kind", PRINCIPAL_KINDS),
        one_of("role", DESK_ROLES),
        principal_ref("principal_id"),
        Index("ix_desk_members_principal", "principal_kind", "principal_id"),
    )

    desk_id: Mapped[str] = mapped_column(Text, ForeignKey("desks.id", ondelete="RESTRICT"), primary_key=True)
    principal_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    principal_id: Mapped[str] = mapped_column(Text, primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    display_name: Mapped[str | None] = mapped_column(Text)
    added_at: Mapped[dt.datetime] = TS(default_now=True)
    added_by_id: Mapped[str | None] = mapped_column(Text)


class DeskFolderRow(Base):
    """A folder attached to a desk, pinned by its Nextcloud file id (contract security rule 6)."""

    __tablename__ = "desk_folders"
    __table_args__ = (
        prefixed("id", "fld"),
        one_of("access", FOLDER_ACCESS),
        one_of("kind", FOLDER_KINDS),
        one_of("attached_by_kind", ACTOR_KINDS),
        CheckConstraint("nc_file_id >= 1", name="nc_file_id_positive"),
        UniqueConstraint("desk_id", "id"),
        UniqueConstraint("desk_id", "nc_file_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    path: Mapped[str] = mapped_column(Text, nullable=False)
    nc_file_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    access: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    layout_created: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    attached_at: Mapped[dt.datetime] = TS(default_now=True)
    attached_by_kind: Mapped[str] = mapped_column(Text, nullable=False)
    attached_by_id: Mapped[str] = mapped_column(Text, nullable=False)


class Employee(Base):
    """An AI employee of a desk (contract ``AiEmployee``)."""

    __tablename__ = "employees"
    __table_args__ = (
        prefixed("id", "emp"),
        one_of("role", AI_ROLES),
        one_of("model_alias", MODEL_ALIASES),
        UniqueConstraint("desk_id", "id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    role: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    forge_bot_id: Mapped[str | None] = mapped_column(Text)
    model_alias: Mapped[str] = mapped_column(Text, nullable=False)
    stopped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    stopped_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


# ---------------------------------------------------------------------------
# Library index
# ---------------------------------------------------------------------------


class FileRow(Base):
    """A library file of a desk (``fil_``), stable across moves, renames and versions."""

    __tablename__ = "files"
    __table_args__ = (
        prefixed("id", "fil"),
        prefixed("folder_id", "fld"),
        prefixed("current_version_id", "fv"),
        one_of("kind", ("file", "folder")),
        CheckConstraint("nc_file_id >= 1", name="nc_file_id_positive"),
        UniqueConstraint("desk_id", "id"),
        UniqueConstraint("desk_id", "nc_file_id"),
        in_desk(["folder_id"], "desk_folders"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    folder_id: Mapped[str] = mapped_column(Text, nullable=False)
    nc_file_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'file'"))
    path: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    media_type: Mapped[str | None] = mapped_column(Text)
    current_version_id: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[dt.datetime | None] = TS(nullable=True)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class FileVersionRow(Base):
    """One stored version of a library file (``fv_``)."""

    __tablename__ = "file_versions"
    __table_args__ = (
        prefixed("id", "fv"),
        prefixed("change_set_id", "cs"),
        sha256_col("sha256"),
        one_of("modified_by_kind", ACTOR_KINDS, nullable=True),
        CheckConstraint("size >= 0", name="size_nonnegative"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["file_id"], "files"),
        Index("ix_file_versions_file", "desk_id", "file_id", "modified_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    nc_version: Mapped[str | None] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    modified_at: Mapped[dt.datetime] = TS()
    modified_by_kind: Mapped[str | None] = mapped_column(Text)
    modified_by_id: Mapped[str | None] = mapped_column(Text)
    by_ai: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    change_set_id: Mapped[str | None] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


# ---------------------------------------------------------------------------
# Workbook models
# ---------------------------------------------------------------------------


class WorkbookModelRow(Base):
    """An onboarded workbook of a desk and the model version in force."""

    __tablename__ = "workbook_models"
    __table_args__ = (
        prefixed("current_model_version_id", "mv"),
        one_of("state", WORKBOOK_STATES),
        in_desk(["file_id"], "files"),
    )

    desk_id: Mapped[str] = mapped_column(Text, ForeignKey("desks.id", ondelete="RESTRICT"), primary_key=True)
    file_id: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    current_model_version_id: Mapped[str | None] = mapped_column(Text)
    read_only_reason: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    holds: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    onboarded_at: Mapped[dt.datetime | None] = TS(nullable=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class ModelVersionRow(Base):
    """One version of a workbook model (``mv_``); ``model`` is the contract ``WorkbookModel`` document."""

    __tablename__ = "model_versions"
    __table_args__ = (
        prefixed("id", "mv"),
        one_of("classification", MODEL_CLASSIFICATIONS, nullable=True),
        CheckConstraint("version_no >= 1", name="version_no_positive"),
        UniqueConstraint("desk_id", "id"),
        UniqueConstraint("desk_id", "file_id", "version_no"),
        in_desk(["file_id"], "files"),
        in_desk(["file_version_id"], "file_versions"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    file_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    classification: Mapped[str | None] = mapped_column(Text)
    model: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    created_by_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'service'"))
    created_by_id: Mapped[str] = mapped_column(Text, nullable=False)


class ModelRuleRow(Base):
    """A rule of a model version with its review state (``rul_`` ids are content hashes)."""

    __tablename__ = "model_rules"
    __table_args__ = (
        prefixed("rule_id", "rul"),
        one_of("status", ITEM_STATUSES),
        in_desk(["model_version_id"], "model_versions"),
        Index("ix_model_rules_rule", "desk_id", "rule_id"),
    )

    desk_id: Mapped[str] = DeskFK()
    model_version_id: Mapped[str] = mapped_column(Text, primary_key=True)
    rule_id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'inferred'"))
    rule: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reviewed_by_id: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[dt.datetime | None] = TS(nullable=True)


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


class ExtractionRow(Base):
    """Everything read from one document (``ext_``); ``extraction`` is the contract document."""

    __tablename__ = "extractions"
    __table_args__ = (
        prefixed("id", "ext"),
        sha256_col("document_sha256"),
        one_of("doc_type", EXTRACTION_DOC_TYPES),
        one_of("status", EXTRACTION_STATUSES),
        UniqueConstraint("desk_id", "id"),
        UniqueConstraint("desk_id", "document_sha256", "pipeline_version"),
        in_desk(["file_id"], "files"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    file_id: Mapped[str | None] = mapped_column(Text)
    document_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    doc_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    pipeline_version: Mapped[str] = mapped_column(Text, nullable=False)
    extraction: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class ExtractionFieldRow(Base):
    """One extracted field, searchable; ``section``/``row_index`` are empty for header fields."""

    __tablename__ = "extraction_fields"
    __table_args__ = (
        prefixed("citation_id", "cit"),
        prefixed("decision_id", "dec"),
        one_of("status", FIELD_STATUSES),
        CheckConstraint("row_index >= -1", name="row_index_range"),
        in_desk(["extraction_id"], "extractions"),
    )

    desk_id: Mapped[str] = DeskFK()
    extraction_id: Mapped[str] = mapped_column(Text, primary_key=True)
    section: Mapped[str] = mapped_column(Text, primary_key=True, server_default=text("''"))
    row_index: Mapped[int] = mapped_column(Integer, primary_key=True, server_default=text("-1"))
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    value_raw: Mapped[str | None] = mapped_column(Text)
    value_normalized: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str | None] = mapped_column(Text)
    citation_id: Mapped[str | None] = mapped_column(Text)
    decision_id: Mapped[str | None] = mapped_column(Text)
    field: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


# ---------------------------------------------------------------------------
# Change sets
# ---------------------------------------------------------------------------

# The people who cited instructions to a change set, from its stored instructions (never from bot input).
INSTRUCTION_BY_EXPR = "jsonb_path_query_array(instructions, '$[*].by ? (@.kind == \"person\").id')"


class ChangeSetRow(Base):
    """A change set (``cs_``). ``document`` is the full contract ``ChangeSet``; the columns are what the
    database itself must enforce or index. ``maker_*``, ``on_behalf_of_id`` and ``instructions`` are set
    once at proposal and never change (trigger ``change_sets_identity_frozen``)."""

    __tablename__ = "change_sets"
    __table_args__ = (
        prefixed("id", "cs"),
        prefixed("work_item_id", "itm"),
        prefixed("previous_attempt_id", "cs"),
        prefixed("rebased_from_id", "cs"),
        prefixed("reverts_id", "cs"),
        prefixed("impact_report_id", "imp"),
        one_of("state", CHANGE_SET_STATES),
        one_of("purpose", CHANGE_SET_PURPOSES),
        one_of("tier", TIERS, nullable=True),
        one_of("tier_floor", TIERS, nullable=True),
        one_of("maker_kind", ACTOR_KINDS),
        principal_ref("maker_id"),
        CheckConstraint("attempt >= 1", name="attempt_positive"),
        CheckConstraint("jsonb_typeof(instructions) = 'array'", name="instructions_array"),
        # A mutant (V3) never waits for approval and is never applied (contract decision 2).
        CheckConstraint(
            "purpose <> 'mutation' OR state NOT IN ('waiting_approval', 'approved', 'applying', 'applied')",
            name="mutation_never_reaches_people",
        ),
        UniqueConstraint("desk_id", "id"),
        Index("ix_change_sets_state", "desk_id", "state"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    state: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'normal'"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    task_type: Mapped[str] = mapped_column(Text, nullable=False)
    maker_kind: Mapped[str] = mapped_column(Text, nullable=False)
    maker_id: Mapped[str] = mapped_column(Text, nullable=False)
    on_behalf_of_id: Mapped[str | None] = mapped_column(Text)
    instructions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    instruction_by: Mapped[list[Any]] = mapped_column(JSONB, Computed(INSTRUCTION_BY_EXPR, persisted=True))
    work_item_id: Mapped[str | None] = mapped_column(Text)
    tier: Mapped[str | None] = mapped_column(Text)
    # Highest tier ever assigned, kept by the change_sets_guard trigger (0005_approval_gate): the tier never
    # drops below it, and a set above T0 never takes the T0 shortcut.
    tier_floor: Mapped[str | None] = mapped_column(Text)
    shadow: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    previous_attempt_id: Mapped[str | None] = mapped_column(Text)
    rebased_from_id: Mapped[str | None] = mapped_column(Text)
    reverts_id: Mapped[str | None] = mapped_column(Text)
    impact_report_id: Mapped[str | None] = mapped_column(Text)
    max_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str | None] = mapped_column(Text)
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class ChangeOpRow(Base):
    """One operation of a change set, in order (contract ``ChangeOp``)."""

    __tablename__ = "change_ops"
    __table_args__ = (
        prefixed("file_id", "fil"),
        CheckConstraint("op_index >= 0", name="op_index_nonnegative"),
        in_desk(["change_set_id"], "change_sets"),
    )

    desk_id: Mapped[str] = DeskFK()
    change_set_id: Mapped[str] = mapped_column(Text, primary_key=True)
    op_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    file_id: Mapped[str | None] = mapped_column(Text)
    op: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class ImpactReportRow(Base):
    """An impact report (``imp_``)."""

    __tablename__ = "impact_reports"
    __table_args__ = (
        prefixed("id", "imp"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["change_set_id"], "change_sets"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    change_set_id: Mapped[str | None] = mapped_column(Text)
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class CheckResultRow(Base):
    """One validation step result (``chk_``)."""

    __tablename__ = "check_results"
    __table_args__ = (
        prefixed("id", "chk"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["change_set_id"], "change_sets"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    change_set_id: Mapped[str] = mapped_column(Text, nullable=False)
    step: Mapped[str] = mapped_column(Text, nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


# ---------------------------------------------------------------------------
# Decisions and approvals
# ---------------------------------------------------------------------------


class DecisionRow(Base):
    """Something waiting for a person (``dec_``). A wait of days is a row with ``status = 'open'`` and an
    ``escalate_at`` time; it never expires silently. ``key_figure_expected`` (the figure a T3 approver
    must type) is not readable by the app role: only ``decision_figure_matches()`` compares it."""

    __tablename__ = "decisions"
    __table_args__ = (
        prefixed("id", "dec"),
        prefixed("change_set_id", "cs"),
        prefixed("extraction_id", "ext"),
        prefixed("finding_id", "fnd"),
        prefixed("file_id", "fil"),
        prefixed("model_version_id", "mv"),
        prefixed("shadow_comparison_id", "shc"),
        prefixed("work_item_id", "itm"),
        prefixed("employee_id", "emp"),
        one_of("kind", DECISION_KINDS),
        one_of("status", DECISION_STATUSES),
        one_of("tier", TIERS, nullable=True),
        CheckConstraint("escalation_level >= 0", name="escalation_level_nonnegative"),
        CheckConstraint("approvals_required >= 0", name="approvals_required_nonnegative"),
        CheckConstraint("(status = 'open') = (decided_at IS NULL)", name="decided_at_iff_closed"),
        CheckConstraint("kind <> 'change_approval' OR change_set_id IS NOT NULL", name="approval_has_cs"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["change_set_id"], "change_sets"),
        Index(
            "ix_decisions_escalate_at",
            "escalate_at",
            postgresql_where=text("status = 'open' AND escalate_at IS NOT NULL"),
        ),
        Index("ix_decisions_open", "desk_id", "status", "kind"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    optional: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    title: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    tier: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str | None] = mapped_column(Text)
    change_set_id: Mapped[str | None] = mapped_column(Text)
    extraction_id: Mapped[str | None] = mapped_column(Text)
    field_name: Mapped[str | None] = mapped_column(Text)
    finding_id: Mapped[str | None] = mapped_column(Text)
    file_id: Mapped[str | None] = mapped_column(Text)
    model_version_id: Mapped[str | None] = mapped_column(Text)
    shadow_comparison_id: Mapped[str | None] = mapped_column(Text)
    work_item_id: Mapped[str | None] = mapped_column(Text)
    employee_id: Mapped[str | None] = mapped_column(Text)
    question: Mapped[str | None] = mapped_column(Text)
    options: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    policy: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    approvals_required: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    second_approver_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    requires_typed_figure: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    key_figure_expected: Mapped[Decimal | None] = deferred(mapped_column(MONEY))
    single_approver_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    assigned_to: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    delegated_to_id: Mapped[str | None] = mapped_column(Text)
    escalation_level: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    escalate_at: Mapped[dt.datetime | None] = TS(nullable=True)
    escalated_to: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    resolution: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    decided_at: Mapped[dt.datetime | None] = TS(nullable=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class ApprovalRow(Base):
    """One person's action on a change-approval decision (contract ``Approval``). Insert-only.

    Separation of duties is enforced in the database twice: trigger ``approvals_enforce`` copies the
    change set's maker, on-behalf-of person and instruction givers onto the row (any values supplied by the
    caller are overwritten) and refuses the row with a clear message, and the CHECK
    ``separation_of_duties`` refuses it again on those copied columns. The app role may only insert an
    approval whose ``approver_id`` is the acting user and who holds an approver role on the desk
    (``approver`` or ``second_approver``; ``owner`` only on a single-approver decision). The trigger records
    that role in ``approver_role`` and copies ``single_approver_mode`` from the decision; ``typed_figure_ok``
    is set only by ``decision_approve()`` (the app has no column privilege for these three). Migration
    ``0004_authz``."""

    __tablename__ = "approvals"
    __table_args__ = (
        prefixed("decision_id", "dec"),
        prefixed("change_set_id", "cs"),
        principal_ref("approver_id"),
        one_of("verdict", APPROVAL_VERDICTS),
        one_of("approver_role", APPROVER_ROLES, nullable=True),
        CheckConstraint(
            "approver_id <> maker_id AND approver_id IS DISTINCT FROM on_behalf_of_id "
            "AND NOT (instruction_by ? approver_id)",
            name="separation_of_duties",
        ),
        UniqueConstraint("decision_id", "approver_id"),
        in_desk(["decision_id"], "decisions"),
        in_desk(["change_set_id"], "change_sets"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    decision_id: Mapped[str] = mapped_column(Text, nullable=False)
    change_set_id: Mapped[str] = mapped_column(Text, nullable=False)
    approver_id: Mapped[str] = mapped_column(Text, nullable=False)
    verdict: Mapped[str] = mapped_column(Text, nullable=False)
    typed_figure_ok: Mapped[bool | None] = mapped_column(Boolean)
    cell_verdicts: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    comment: Mapped[str | None] = mapped_column(Text)
    delegated_from_id: Mapped[str | None] = mapped_column(Text)
    single_approver_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # Set by the trigger from the approver's desk roles (NULL only on rows recorded before 0004_authz).
    approver_role: Mapped[str | None] = mapped_column(Text)
    # The directory group whose membership row granted the role (NULL: the user's own row). At close the
    # same row must still exist, so a removed or demoted approver no longer counts.
    approver_group: Mapped[str | None] = mapped_column(Text)
    # Copied from the change set by the trigger; never trusted from the caller.
    maker_id: Mapped[str] = mapped_column(Text, nullable=False)
    on_behalf_of_id: Mapped[str | None] = mapped_column(Text)
    instruction_by: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    at: Mapped[dt.datetime] = TS(default_now=True)


# ---------------------------------------------------------------------------
# Findings, human changes, aliases
# ---------------------------------------------------------------------------


class FindingRow(Base):
    """A finding (``fnd_``) with a stable key: reruns update the same row."""

    __tablename__ = "findings"
    __table_args__ = (
        prefixed("id", "fnd"),
        prefixed("rule_id", "rul"),
        prefixed("model_version_id", "mv"),
        prefixed("file_id", "fil"),
        prefixed("decision_id", "dec"),
        one_of("source", FINDING_SOURCES),
        one_of("severity", FINDING_SEVERITIES),
        one_of("status", FINDING_STATUSES),
        one_of("opened_by_kind", ACTOR_KINDS),
        CheckConstraint("run_count >= 1", name="run_count_positive"),
        CheckConstraint("char_length(key) BETWEEN 1 AND 512", name="key_length"),
        UniqueConstraint("desk_id", "id"),
        UniqueConstraint("desk_id", "key"),
        Index("ix_findings_status", "desk_id", "status"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    key: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    rule_id: Mapped[str | None] = mapped_column(Text)
    model_version_id: Mapped[str | None] = mapped_column(Text)
    check_id: Mapped[str | None] = mapped_column(Text)
    match_rule_id: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    title: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    subject: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    file_id: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    currency: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    opened_by_kind: Mapped[str] = mapped_column(Text, nullable=False)
    opened_by_id: Mapped[str] = mapped_column(Text, nullable=False)
    opened_at: Mapped[dt.datetime] = TS(default_now=True)
    last_seen_at: Mapped[dt.datetime] = TS(default_now=True)
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    closed_at: Mapped[dt.datetime | None] = TS(nullable=True)
    ruling: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    decision_id: Mapped[str | None] = mapped_column(Text)


class HumanChangeRow(Base):
    """A person's write to an onboarded workbook (``hch_``)."""

    __tablename__ = "human_changes"
    __table_args__ = (
        prefixed("id", "hch"),
        principal_ref("by_id"),
        CheckConstraint("cells >= 0 AND rows_added >= 0", name="counts_nonnegative"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["file_id"], "files"),
        in_desk(["from_version_id"], "file_versions"),
        in_desk(["to_version_id"], "file_versions"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    from_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    to_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    by_id: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[dt.datetime] = TS()
    cells: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rows_added: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    structural: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    overwrote_ai: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class AliasRow(Base):
    """A counterparty or item alias of a desk: the match key of a name as written, to its canonical form."""

    __tablename__ = "aliases"
    __table_args__ = (
        UniqueConstraint("desk_id", "kind", "match_key"),
        one_of("source", ("person", "onboarding", "reconciliation", "import")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    match_key: Mapped[str] = mapped_column(Text, nullable=False)
    as_written: Mapped[str] = mapped_column(Text, nullable=False)
    canonical: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


# ---------------------------------------------------------------------------
# Quality: autonomy, shadow, evaluation, mutation, canaries
# ---------------------------------------------------------------------------


class AutonomyLevelRow(Base):
    """Autonomy of one workbook and task type (contract ``AutonomyEntry``)."""

    __tablename__ = "autonomy_levels"
    __table_args__ = (
        one_of("level", AUTONOMY_LEVELS),
        one_of("set_by_kind", ACTOR_KINDS),
        in_desk(["file_id"], "files"),
    )

    desk_id: Mapped[str] = mapped_column(Text, ForeignKey("desks.id", ondelete="RESTRICT"), primary_key=True)
    file_id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_type: Mapped[str] = mapped_column(Text, primary_key=True)
    level: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'shadow'"))
    since: Mapped[dt.datetime] = TS(default_now=True)
    set_by_kind: Mapped[str] = mapped_column(Text, nullable=False)
    set_by_id: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    reason: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class ShadowComparisonRow(Base):
    """A shadow proposal compared with what a person entered (``shc_``)."""

    __tablename__ = "shadow_comparisons"
    __table_args__ = (
        prefixed("id", "shc"),
        prefixed("change_set_id", "cs"),
        prefixed("human_change_id", "hch"),
        one_of("match", SHADOW_MATCHES),
        CheckConstraint("compared >= 0 AND agreed >= 0 AND agreed <= compared", name="counts_valid"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["file_id"], "files"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    task_type: Mapped[str] = mapped_column(Text, nullable=False)
    match: Mapped[str] = mapped_column(Text, nullable=False)
    change_set_id: Mapped[str | None] = mapped_column(Text)
    human_change_id: Mapped[str | None] = mapped_column(Text)
    compared: Mapped[int] = mapped_column(Integer, nullable=False)
    agreed: Mapped[int] = mapped_column(Integer, nullable=False)
    candidate: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class EvalExampleRow(Base):
    """A labelled production example (``evx_``). The database refuses anything but production data."""

    __tablename__ = "eval_examples"
    __table_args__ = (
        prefixed("id", "evx"),
        CheckConstraint("data_kind = 'production'", name="production_only"),
        one_of("source", EVAL_SOURCES),
        one_of("strength", EVAL_STRENGTHS),
        one_of("task", EVAL_TASKS),
        CheckConstraint(
            "(source = 'approval_uncorrected') = (strength = 'weak')", name="weak_iff_uncorrected"
        ),
        UniqueConstraint("desk_id", "id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    data_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'production'"))
    source: Mapped[str] = mapped_column(Text, nullable=False)
    strength: Mapped[str] = mapped_column(Text, nullable=False)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class MutationRunRow(Base):
    """One machine mutation test (V3): a corrupted copy of an approved change set and which guard caught
    it. Not visible to the app role."""

    __tablename__ = "mutation_runs"
    __table_args__ = (
        prefixed("source_change_set_id", "cs"),
        prefixed("mutant_change_set_id", "cs"),
        in_desk(["source_change_set_id"], "change_sets"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    source_change_set_id: Mapped[str] = mapped_column(Text, nullable=False)
    mutant_change_set_id: Mapped[str | None] = mapped_column(Text)
    mutation_kind: Mapped[str] = mapped_column(Text, nullable=False)
    caught: Mapped[bool | None] = mapped_column(Boolean)
    caught_by: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class CanaryRow(Base):
    """A reviewer canary (Q1). Canary state is invisible on the wire (contract decision 2), so the app role
    has no privilege on this table at all."""

    __tablename__ = "canaries"
    __table_args__ = (
        prefixed("decision_id", "dec"),
        prefixed("change_set_id", "cs"),
        principal_ref("planted_for_id"),
        one_of("outcome", CANARY_OUTCOMES),
        in_desk(["decision_id"], "decisions"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    decision_id: Mapped[str] = mapped_column(Text, nullable=False)
    change_set_id: Mapped[str | None] = mapped_column(Text)
    planted_for_id: Mapped[str] = mapped_column(Text, nullable=False)
    mutation_kind: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    resolved_at: Mapped[dt.datetime | None] = TS(nullable=True)


# ---------------------------------------------------------------------------
# Work queue
# ---------------------------------------------------------------------------


class JobRow(Base):
    """A queue job (``desk.store.queue.PgQueue``). ``id`` is an integer as in ``interfaces.Job``.
    Lower ``priority`` runs first (0-9, as ``WorkItem.priority``)."""

    __tablename__ = "jobs"
    __table_args__ = (
        one_of("state", JOB_STATES),
        CheckConstraint("priority BETWEEN 0 AND 9", name="priority_range"),
        CheckConstraint("attempts >= 0 AND max_attempts >= 1", name="attempts_valid"),
        CheckConstraint("kind ~ '^[a-z][a-z0-9_.]{0,63}$'", name="kind_slug"),
        CheckConstraint(
            "state <> 'running' OR (lease_until IS NOT NULL AND claimed_by IS NOT NULL)", name="lease"
        ),
        CheckConstraint(
            "state <> 'parked' OR parked_event IS NOT NULL OR run_after < 'infinity'", name="park"
        ),
        Index(
            "ix_jobs_claimable",
            "kind",
            "priority",
            "run_after",
            "id",
            postgresql_where=text("state IN ('queued', 'parked')"),
        ),
        Index("ix_jobs_lease", "lease_until", postgresql_where=text("state = 'running'")),
        Index(
            "ix_jobs_parked_event",
            "parked_event",
            postgresql_where=text("state = 'parked' AND parked_event IS NOT NULL"),
        ),
        Index(
            "uq_jobs_dedupe_active",
            text("coalesce(desk_id, '')"),
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL AND state IN ('queued', 'running', 'parked')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    desk_id: Mapped[str | None] = mapped_column(Text, ForeignKey("desks.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("5"))
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    dedupe_key: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))
    run_after: Mapped[dt.datetime] = TS(default_now=True)
    lease_until: Mapped[dt.datetime | None] = TS(nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[dt.datetime | None] = TS(nullable=True)
    parked_event: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)
    finished_at: Mapped[dt.datetime | None] = TS(nullable=True)


# ===========================================================================
# S4: the one-package edition (migration 0006_one_package)
# ===========================================================================
#
# Domains below are string literals (PLAN revision 4, S4); P01 reconciles them with ``desk.types``.

LOCALES = ("en", "fa", "ar")
LIBRARY_NODE_KINDS = ("file", "folder")
WORK_ITEM_STATUSES = ("queued", "claimed", "done", "skipped", "needs_person")
WORK_ITEM_DONE_STATUSES = ("done", "skipped", "needs_person")
WORK_ITEM_KINDS = (
    "document_received",
    "extraction_ready",
    "entry_needed",
    "change_set_rejected",
    "decision_returned",
    "finding_to_investigate",
    "reconciliation_leftover",
    "question_answered",
    "report_due",
    "other",
    "person_request",
)
FEEDBACK_KINDS = ("bug", "idea", "question")
FEEDBACK_STATUSES = ("new", "planned", "fixed", "declined")
SCREENSHOT_MEDIA_TYPES = ("image/png", "image/jpeg", "image/webp")  # contract ScreenshotUpload
CLIENT_ERROR_KINDS = ("render_error", "unhandled_rejection", "server_error")
HTTP_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")
SLUG_RE_SQL = "^[a-z][a-z0-9_.-]{0,63}$"
# A file or folder name in the built-in library: one path segment, NFC, no separator, no control or bidi
# control character, not "." or "..". (LB1 re-validates; this is the database's own floor.)
NODE_NAME_CHECK = (
    "char_length(name) BETWEEN 1 AND 255 AND name IS NFC NORMALIZED AND name NOT IN ('.', '..') "
    "AND name !~ '[/\\\\\\x01-\\x1f\\x7f-\\x9f\\u202a-\\u202e\\u2066-\\u2069]'"
)


def desk_ref(column: str) -> CheckConstraint:
    """CHECK for an optional desk id in a table that is not desk-scoped (no foreign key: removing a desk,
    e.g. SD1's demo desk, must not be blocked by an operations log)."""
    return CheckConstraint(f"{column} ~ '^dsk_{ID_BODY}$'", name=f"{column}_prefix")


# ---------------------------------------------------------------------------
# Identity (role desk_identity only; desk_app and desk_worker have no privilege)
# ---------------------------------------------------------------------------


class UserRow(Base):
    """A person (``usr_``). The id is the internal subject id, given at creation and never changed:
    approvals, desk roles and the audit chain store it, and external identities (``identity_links``) are
    linked to it later. ``password_hash`` is argon2id (``NULL`` for a person who signs in only through a
    linked external identity) and is readable only by ``desk_identity``. People are disabled, never
    deleted."""

    __tablename__ = "users"
    __table_args__ = (
        prefixed("id", "usr"),
        one_of("locale", LOCALES),
        CheckConstraint(
            "char_length(username) BETWEEN 1 AND 128 AND username = lower(username) "
            "AND username ~ '^[a-z0-9][a-z0-9._@-]*$'",
            name="username_canonical",
        ),
        CheckConstraint("char_length(display_name) BETWEEN 1 AND 200", name="display_name_length"),
        CheckConstraint(
            "password_hash IS NULL OR password_hash ~ '^\\$argon2id\\$'", name="password_hash_argon2id"
        ),
        CheckConstraint("failed_logins >= 0", name="failed_logins_nonnegative"),
        UniqueConstraint("username"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    username: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    locale: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'fa'"))
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    password_hash: Mapped[str | None] = deferred(mapped_column(Text))
    password_changed_at: Mapped[dt.datetime | None] = TS(nullable=True)
    failed_logins: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    disabled_at: Mapped[dt.datetime | None] = TS(nullable=True)
    last_login_at: Mapped[dt.datetime | None] = TS(nullable=True)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class UserSessionRow(Base):
    """A sign-in session. Only the SHA-256 of the 32-byte cookie value is stored, never the cookie.
    12 hours idle (``last_seen_at``, checked by ID1) and 7 days at most (CHECK)."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        sha256_col("token_sha256"),
        CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + interval '7 days'", name="lifetime"
        ),
        UniqueConstraint("token_sha256"),
        Index("ix_user_sessions_user", "user_id"),
        Index("ix_user_sessions_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    token_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    last_seen_at: Mapped[dt.datetime] = TS(default_now=True)
    expires_at: Mapped[dt.datetime] = TS()
    revoked_at: Mapped[dt.datetime | None] = TS(nullable=True)
    address: Mapped[str | None] = mapped_column(Text)
    user_agent: Mapped[str | None] = mapped_column(Text)


class LoginAttemptRow(Base):
    """A sign-in attempt, for ID1's limit (ten wrong attempts per address in 15 minutes) without state in
    a process. Not in S4's list; added so ID1 stays stateless (see the migration docstring)."""

    __tablename__ = "login_attempts"
    __table_args__ = (
        CheckConstraint("char_length(address) BETWEEN 1 AND 64", name="address_length"),
        Index("ix_login_attempts_address", "address", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    username: Mapped[str | None] = mapped_column(Text)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    at: Mapped[dt.datetime] = TS(default_now=True)


class GroupRow(Base):
    """A local group (``grp_``); a desk role given to a group names its id (``desk_members``)."""

    __tablename__ = "groups"
    __table_args__ = (
        prefixed("id", "grp"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="name_length"),
        UniqueConstraint("name"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class GroupMemberRow(Base):
    """A person in a local group."""

    __tablename__ = "group_members"
    __table_args__ = (Index("ix_group_members_user", "user_id"),)

    group_id: Mapped[str] = mapped_column(
        Text, ForeignKey("groups.id", ondelete="RESTRICT"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    added_at: Mapped[dt.datetime] = TS(default_now=True)
    added_by_id: Mapped[str | None] = mapped_column(Text)


class IdentityLinkRow(Base):
    """An external identity (e.g. an OpenID Connect subject in phase 3) linked to a person's stable id."""

    __tablename__ = "identity_links"
    __table_args__ = (
        CheckConstraint(f"provider ~ '{SLUG_RE_SQL}'", name="provider_slug"),
        principal_ref("external_subject"),
        Index("ix_identity_links_user", "user_id"),
    )

    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    external_subject: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    linked_at: Mapped[dt.datetime] = TS(default_now=True)


# ---------------------------------------------------------------------------
# Built-in library (role desk_library only)
# ---------------------------------------------------------------------------


class LibraryNodeRow(Base):
    """A file or folder of the built-in library. ``id`` is the integer stored in ``nc_file_id``
    (``desk_folders``, ``files``); it never changes across renames and moves. The ETag of a file is its
    content's SHA-256 (``sha256``). No row holds a file-system path: the path is the chain of names."""

    __tablename__ = "library_nodes"
    __table_args__ = (
        one_of("kind", LIBRARY_NODE_KINDS),
        sha256_col("sha256"),
        CheckConstraint(NODE_NAME_CHECK, name="name_segment"),
        CheckConstraint(
            "(kind = 'folder' AND sha256 IS NULL AND size IS NULL) "
            "OR (kind = 'file' AND sha256 IS NOT NULL AND size >= 0)",
            name="content_by_kind",
        ),
        CheckConstraint("parent_id IS DISTINCT FROM id", name="not_own_parent"),
        Index(
            "uq_library_nodes_live_name",
            "parent_id",
            "name",
            unique=True,
            postgresql_where=text("parent_id IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index(
            "uq_library_nodes_live_root_name",
            "name",
            unique=True,
            postgresql_where=text("parent_id IS NULL AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("library_nodes.id", ondelete="RESTRICT")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str | None] = mapped_column(Text)
    size: Mapped[int | None] = mapped_column(BigInteger)
    media_type: Mapped[str | None] = mapped_column(Text)
    mtime: Mapped[dt.datetime] = TS(default_now=True)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    deleted_at: Mapped[dt.datetime | None] = TS(nullable=True)


class LibraryVersionRow(Base):
    """One stored version of a library file. The bytes are kept write-once by content hash
    (``<root>/.desk/versions/``), so a version row is never rewritten (only its label may be set)."""

    __tablename__ = "library_versions"
    __table_args__ = (
        sha256_col("sha256"),
        prefixed("change_set_id", "cs"),
        one_of("author_kind", ACTOR_KINDS, nullable=True),
        CheckConstraint("size >= 0", name="size_nonnegative"),
        CheckConstraint("version_no >= 1", name="version_no_positive"),
        UniqueConstraint("node_id", "version_no"),
        Index("ix_library_versions_sha256", "sha256"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    node_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("library_nodes.id", ondelete="RESTRICT"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_kind: Mapped[str | None] = mapped_column(Text)
    author_id: Mapped[str | None] = mapped_column(Text)
    change_set_id: Mapped[str | None] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class LibraryLockRow(Base):
    """A lock on a library file (one holder at a time)."""

    __tablename__ = "library_locks"
    __table_args__ = (
        one_of("holder_kind", ACTOR_KINDS),
        CheckConstraint("char_length(holder_id) BETWEEN 1 AND 256", name="holder_id_length"),
        CheckConstraint("expires_at IS NULL OR expires_at > acquired_at", name="expiry_after_acquire"),
    )

    node_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("library_nodes.id", ondelete="RESTRICT"), primary_key=True
    )
    holder_kind: Mapped[str] = mapped_column(Text, nullable=False)
    holder_id: Mapped[str] = mapped_column(Text, nullable=False)
    acquired_at: Mapped[dt.datetime] = TS(default_now=True)
    expires_at: Mapped[dt.datetime | None] = TS(nullable=True)


class LibraryAclRow(Base):
    """Access of a person or local group to a library folder (answers ``user_folder_access``)."""

    __tablename__ = "library_acl"
    __table_args__ = (
        one_of("principal_kind", PRINCIPAL_KINDS),
        principal_ref("principal_id"),
        CheckConstraint("(NOT can_write OR can_read) AND (NOT can_share OR can_read)", name="read_implied"),
        Index("ix_library_acl_principal", "principal_kind", "principal_id"),
    )

    node_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("library_nodes.id", ondelete="RESTRICT"), primary_key=True
    )
    principal_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    principal_id: Mapped[str] = mapped_column(Text, primary_key=True)
    can_read: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    can_write: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    can_share: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    granted_at: Mapped[dt.datetime] = TS(default_now=True)
    granted_by_id: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------
# Desk-scoped S4 tables (row-level security like S1)
# ---------------------------------------------------------------------------


class WorkItemRow(Base):
    """A unit of work for an AI employee (contract ``WorkItem``, ``itm_``; CHANGES.md S1 change 3). The
    claim is held here, so C1 can check that an instruction cites an item the proposing employee claimed.
    A person's request ("Ask the desk") is a queued item with ``requested_by_id`` = that person."""

    __tablename__ = "work_items"
    __table_args__ = (
        prefixed("id", "itm"),
        prefixed("claimed_by", "emp"),
        one_of("kind", WORK_ITEM_KINDS),
        one_of("status", WORK_ITEM_STATUSES),
        one_of("role", AI_ROLES, nullable=True),
        CheckConstraint("priority BETWEEN 0 AND 9", name="priority_range"),
        CheckConstraint("char_length(instructions) <= 8000", name="instructions_length"),
        CheckConstraint("char_length(outcome_note) <= 8000", name="outcome_note_length"),
        CheckConstraint(
            "status <> 'claimed' OR (claimed_by IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="claim_held",
        ),
        CheckConstraint(
            "(status IN ('done', 'skipped', 'needs_person')) = (completed_at IS NOT NULL)",
            name="completed_at_iff_finished",
        ),
        CheckConstraint("jsonb_typeof(refs) = 'object'", name="refs_object"),
        CheckConstraint(
            "jsonb_typeof(change_set_ids) = 'array' AND jsonb_typeof(finding_ids) = 'array'",
            name="outcome_arrays",
        ),
        principal_ref("requested_by_id"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["claimed_by"], "employees"),
        Index("ix_work_items_next", "desk_id", "status", "priority", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("5"))
    role: Mapped[str | None] = mapped_column(Text)
    title: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    instructions: Mapped[str | None] = mapped_column(Text)
    refs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    requested_by_id: Mapped[str | None] = mapped_column(Text)
    claimed_by: Mapped[str | None] = mapped_column(Text)
    claim_expires_at: Mapped[dt.datetime | None] = TS(nullable=True)
    outcome_note: Mapped[str | None] = mapped_column(Text)
    change_set_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    finding_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'"))
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)
    completed_at: Mapped[dt.datetime | None] = TS(nullable=True)


class CheckoutRow(Base):
    """A read-only copy prepared for an AI employee (contract ``Checkout``, ``cko_``). The id is the
    download capability: the app may read every column but ``id``. It works once and only before
    ``expires_at`` (at most an hour after creation). ``checkout_redeem(id, token_sha256)`` (worker) is the
    only way to mark it used (no role has UPDATE or DELETE), and only for a live token of the checkout's own
    employee while that employee is not stopped; never reset."""

    __tablename__ = "checkouts"
    __table_args__ = (
        prefixed("id", "cko"),
        prefixed("employee_id", "emp"),
        prefixed("file_id", "fil"),
        prefixed("file_version_id", "fv"),
        sha256_col("sha256"),
        CheckConstraint("size >= 0", name="size_nonnegative"),
        CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + interval '1 hour'", name="lifetime"
        ),
        CheckConstraint("used_at IS NULL OR used_at >= created_at", name="used_after_creation"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["employee_id"], "employees"),
        in_desk(["file_id"], "files"),
        in_desk(["file_version_id"], "file_versions"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    employee_id: Mapped[str] = mapped_column(Text, nullable=False)
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    file_version_id: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    etag: Mapped[str | None] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    expires_at: Mapped[dt.datetime] = TS()
    used_at: Mapped[dt.datetime | None] = TS(nullable=True)


class EmployeeTokenRow(Base):
    """The bearer token of an AI employee for the MCP server: only its SHA-256 is stored. Resolved by
    ``employee_token_resolve()`` (worker); the app may list a desk's tokens but never reads the hash."""

    __tablename__ = "employee_tokens"
    __table_args__ = (
        prefixed("employee_id", "emp"),
        sha256_col("token_sha256"),
        CheckConstraint("expires_at IS NULL OR expires_at > created_at", name="expiry_after_creation"),
        UniqueConstraint("token_sha256"),
        UniqueConstraint("desk_id", "id"),
        in_desk(["employee_id"], "employees"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    desk_id: Mapped[str] = DeskFK()
    employee_id: Mapped[str] = mapped_column(Text, nullable=False)
    token_sha256: Mapped[str] = deferred(mapped_column(Text, nullable=False))
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    created_by_id: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[dt.datetime | None] = TS(nullable=True)
    last_used_at: Mapped[dt.datetime | None] = TS(nullable=True)
    revoked_at: Mapped[dt.datetime | None] = TS(nullable=True)


class DeskSecretRow(Base):
    """A desk secret (e.g. Forge's trigger secret), encrypted by the service with ``DESK_SECRET_KEY``
    (``key_id`` names the key, for rotation). The database never sees the plain value; the app sees which
    secrets exist, never the ciphertext."""

    __tablename__ = "desk_secrets"
    __table_args__ = (
        CheckConstraint(f"name ~ '{SLUG_RE_SQL}'", name="name_slug"),
        CheckConstraint("octet_length(ciphertext) BETWEEN 1 AND 65536", name="ciphertext_length"),
        CheckConstraint("char_length(key_id) BETWEEN 1 AND 64", name="key_id_length"),
    )

    desk_id: Mapped[str] = mapped_column(Text, ForeignKey("desks.id", ondelete="RESTRICT"), primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    ciphertext: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    key_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


# ---------------------------------------------------------------------------
# Operations: feedback, client errors, usage, system state (role desk_ops reads; the app appends)
# ---------------------------------------------------------------------------


class FeedbackUploadRow(Base):
    """A feedback screenshot as uploaded by a person (FB1). The bytes live in the feedback store, a
    namespace apart from desk evidence; this row records who uploaded which hash, so feedback can attach
    only its submitter's own uploads (never a bare hash that could name desk evidence)."""

    __tablename__ = "feedback_uploads"
    __table_args__ = (
        sha256_col("sha256"),
        one_of("media_type", SCREENSHOT_MEDIA_TYPES),
        principal_ref("uploaded_by_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_by_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[dt.datetime] = TS(default_now=True)


class FeedbackRow(Base):
    """In-app feedback (``fbk_``, FB1). ``context`` holds the screen, desk, change set, decision or file
    id in view, app version, language and browser; ``screenshot_upload_id`` is one of the submitter's own
    ``feedback_uploads`` (row policy)."""

    __tablename__ = "feedback"
    __table_args__ = (
        prefixed("id", "fbk"),
        desk_ref("desk_id"),
        one_of("kind", FEEDBACK_KINDS),
        one_of("status", FEEDBACK_STATUSES),
        principal_ref("submitted_by_id"),
        CheckConstraint("char_length(body) BETWEEN 1 AND 20000", name="body_length"),
        CheckConstraint("jsonb_typeof(context) = 'object'", name="context_object"),
        CheckConstraint("status <> 'fixed' OR fixed_in_version IS NOT NULL", name="fixed_names_version"),
        Index("ix_feedback_status", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'new'"))
    fixed_in_version: Mapped[str | None] = mapped_column(Text)
    status_note: Mapped[str | None] = mapped_column(Text)
    submitted_by_id: Mapped[str] = mapped_column(Text, nullable=False)
    desk_id: Mapped[str | None] = mapped_column(Text)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'"))
    screenshot_upload_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("feedback_uploads.id", ondelete="RESTRICT")
    )
    created_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)


class ClientErrorRow(Base):
    """An error seen in the browser (error boundary, unhandled rejection, 5xx answer). Never a payload."""

    __tablename__ = "client_errors"
    __table_args__ = (
        one_of("kind", CLIENT_ERROR_KINDS),
        desk_ref("desk_id"),
        principal_ref("user_id"),
        CheckConstraint("status IS NULL OR status BETWEEN 100 AND 599", name="status_range"),
        CheckConstraint("char_length(message) <= 2000", name="message_length"),
        CheckConstraint("char_length(stack) <= 20000", name="stack_length"),
        Index("ix_client_errors_at", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    at: Mapped[dt.datetime] = TS(default_now=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str | None] = mapped_column(Text)
    desk_id: Mapped[str | None] = mapped_column(Text)
    screen: Mapped[str | None] = mapped_column(Text)
    route: Mapped[str | None] = mapped_column(Text)
    status: Mapped[int | None] = mapped_column(SmallInteger)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    stack: Mapped[str | None] = mapped_column(Text)
    app_version: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(Text)
    user_agent: Mapped[str | None] = mapped_column(Text)


class UsageEventRow(Base):
    """One API request: route template, person, desk, duration, status. Never a payload."""

    __tablename__ = "usage_events"
    __table_args__ = (
        one_of("method", HTTP_METHODS),
        desk_ref("desk_id"),
        principal_ref("user_id"),
        CheckConstraint("status BETWEEN 100 AND 599", name="status_range"),
        CheckConstraint("duration_ms >= 0", name="duration_nonnegative"),
        Index("ix_usage_events_at", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    at: Mapped[dt.datetime] = TS(default_now=True)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str | None] = mapped_column(Text)
    desk_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)


class SystemStateRow(Base):
    """Instance-wide state: version, maintenance flag, last backup, last migration. Written by
    ``desk_ops``; readable by the app and workers (a worker stops claiming jobs in maintenance)."""

    __tablename__ = "system_state"
    __table_args__ = (CheckConstraint(f"key ~ '{SLUG_RE_SQL}'", name="key_slug"),)

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[dt.datetime] = TS(default_now=True)
    updated_by: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------
# Inventory used by migrations and tests
# ---------------------------------------------------------------------------

#: Every S1 table, in the order of PLAN.md.
TABLES: tuple[str, ...] = (
    "desks",
    "desk_members",
    "desk_folders",
    "forge_instances",
    "employees",
    "files",
    "file_versions",
    "workbook_models",
    "model_versions",
    "model_rules",
    "extractions",
    "extraction_fields",
    "change_sets",
    "change_ops",
    "impact_reports",
    "check_results",
    "decisions",
    "approvals",
    "findings",
    "human_changes",
    "aliases",
    "autonomy_levels",
    "shadow_comparisons",
    "eval_examples",
    "mutation_runs",
    "canaries",
    "jobs",
)

#: S4 identity tables: role ``desk_identity`` only (``desk_app`` and ``desk_worker`` have no privilege).
IDENTITY_TABLES: tuple[str, ...] = (
    "users",
    "user_sessions",
    "login_attempts",
    "groups",
    "group_members",
    "identity_links",
)

#: S4 built-in library tables: role ``desk_library`` only.
LIBRARY_TABLES: tuple[str, ...] = ("library_nodes", "library_versions", "library_locks", "library_acl")

#: S4 desk-scoped tables, with row-level security by desk like S1.
S4_DESK_TABLES: tuple[str, ...] = ("work_items", "checkouts", "employee_tokens", "desk_secrets")

#: S4 operations tables: role ``desk_ops`` reads (and triages feedback, writes system state); the app
#: appends feedback, client errors and usage as the acting user.
OPS_TABLES: tuple[str, ...] = (
    "feedback",
    "feedback_uploads",
    "client_errors",
    "usage_events",
    "system_state",
)

#: Every S4 table (migration ``0006_one_package``).
S4_TABLES: tuple[str, ...] = IDENTITY_TABLES + LIBRARY_TABLES + S4_DESK_TABLES + OPS_TABLES

#: Every table the models declare.
ALL_TABLES: tuple[str, ...] = TABLES + S4_TABLES

#: The NOLOGIN roles of migration 0006, besides S1's ``desk_app`` and ``desk_worker``.
S4_ROLES: tuple[str, ...] = ("desk_identity", "desk_library", "desk_ops")

_NOT_DESK_SCOPED = "instance-wide, not desk data: no desk_id"

#: Tables without a NOT NULL desk_id column, with the reason (see the module docstring).
TENANT_EXCEPTIONS: dict[str, str] = {
    "desks": "the tenant itself: id is the desk id",
    "forge_instances": "cross-desk registry; app sees only instances hosting its desks; only workers write",
    "jobs": "desk_id NULL allowed for desk-less maintenance jobs (interfaces.Job); app never sees those",
    **{t: f"identity ({_NOT_DESK_SCOPED}); desk_identity only" for t in IDENTITY_TABLES},
    **{t: f"library ({_NOT_DESK_SCOPED}; access in library_acl); desk_library only" for t in LIBRARY_TABLES},
    **{
        t: "operations log: optional desk id without a foreign key (removing a desk is never blocked)"
        for t in ("feedback", "client_errors", "usage_events")
    },
    "feedback_uploads": "operations: a person's own screenshot uploads, not desk data (no desk_id)",
    "system_state": f"instance state ({_NOT_DESK_SCOPED})",
}

#: Tables the app role may not touch at all.
WORKER_ONLY_TABLES: tuple[str, ...] = ("canaries", "mutation_runs")

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"

#: Tables in the Desk database that these models do not declare: owned by another package, which keeps
#: their DDL (S3's ``audit_chain``). Alembic autogenerate and the schema comparison leave them alone.
FOREIGN_TABLES = frozenset({"audit_chain"})


def alembic_include_object(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
    if type_ == "table":
        return name not in FOREIGN_TABLES
    return getattr(getattr(obj, "table", None), "name", None) not in FOREIGN_TABLES


# ---------------------------------------------------------------------------
# Acting identity (per transaction)
# ---------------------------------------------------------------------------


class IdentityError(ValueError):
    """An actor, group or desk id that cannot be set."""


def _check_principal(value: str, what: str) -> str:
    if not isinstance(value, str) or not _PRINCIPAL_RE.fullmatch(value):
        raise IdentityError(f"invalid {what}: {value!r}")
    return value


def set_actor(conn: Connection, user_id: str, groups: Sequence[str] = ()) -> None:
    """Make ``user_id`` (a Keycloak subject id) and its directory ``groups`` the acting identity for the
    current transaction. Must come from the authenticated session, never from bot input."""
    _check_principal(user_id, "user id")
    gs = [_check_principal(g, "group") for g in groups]
    conn.execute(
        text(
            "SELECT set_config('desk.actor_id', :u, true), set_config('desk.actor_groups', :g, true), "
            "set_config('desk.service_desk', '', true)"
        ),
        {"u": user_id, "g": json.dumps(gs, ensure_ascii=False)},
    )


def set_service_desk(conn: Connection, desk_id: str) -> None:
    """Scope a worker transaction to one desk (the desk of the job it is processing)."""
    if not isinstance(desk_id, str) or not _DESK_RE.fullmatch(desk_id):
        raise IdentityError(f"invalid desk id: {desk_id!r}")
    conn.execute(
        text(
            "SELECT set_config('desk.service_desk', :d, true), set_config('desk.actor_id', '', true), "
            "set_config('desk.actor_groups', '', true)"
        ),
        {"d": desk_id},
    )


@contextmanager
def acting_as(engine: Engine, user_id: str, groups: Sequence[str] = ()) -> Iterator[Connection]:
    """One transaction acting for a person: ``with acting_as(engine, sub, groups) as conn: ...``.
    For the ORM, ``Session(bind=conn)`` inside the block."""
    with engine.begin() as conn:
        set_actor(conn, user_id, groups)
        yield conn


@contextmanager
def as_service(engine: Engine, desk_id: str) -> Iterator[Connection]:
    """One worker transaction scoped to ``desk_id``."""
    with engine.begin() as conn:
        set_service_desk(conn, desk_id)
        yield conn


def alembic_config(url: str | None = None, *, connection: Connection | None = None) -> Any:
    """An Alembic ``Config`` for ``office/desk/migrations`` (``command.upgrade(cfg, "head")``)."""
    from alembic.config import Config

    cfg = Config(str(MIGRATIONS_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    if url is not None:
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg

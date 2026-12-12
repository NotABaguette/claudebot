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

#: Tables without a NOT NULL desk_id column, with the reason (see the module docstring).
TENANT_EXCEPTIONS: dict[str, str] = {
    "desks": "the tenant itself: id is the desk id",
    "forge_instances": "cross-desk registry; app sees only instances hosting its desks; only workers write",
    "jobs": "desk_id NULL allowed for desk-less maintenance jobs (interfaces.Job); app never sees those",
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

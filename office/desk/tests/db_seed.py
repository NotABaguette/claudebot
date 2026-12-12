# ruff: noqa: E501  (SQL text)
"""Synthetic rows for the S1 tests: one or more rows in every table for a desk, inserted as the owner
(superuser, so row security does not apply). Synthetic test data only; Persian and Arabic text and both
digit sets on purpose."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection


@dataclass(frozen=True)
class SeededDesk:
    desk: str
    suffix: str
    owner: str  # user who owns the desk
    approver: str  # user with the approver role
    group: str  # directory group with the member role
    requester: str  # on_behalf_of of the change set
    instructor: str  # gave an instruction cited by the change set
    employee: str  # AI employee, maker of the change set
    change_set: str
    decision: str
    file: str
    amount: Decimal


def new_suffix() -> str:
    return uuid.uuid4().hex[:10]


def seed_desk(conn: Connection, label: str) -> SeededDesk:
    s = new_suffix()
    d = SeededDesk(
        desk=f"dsk_{label}{s}",
        suffix=s,
        owner=f"u-owner-{label}-{s}",
        approver=f"u-approver-{label}-{s}",
        group=f"/finance/{label}{s}",
        requester=f"u-requester-{label}-{s}",
        instructor=f"u-instructor-{label}-{s}",
        employee=f"emp_{s}",
        change_set=f"cs_{s}",
        decision=f"dec_{s}",
        file=f"fil_{s}",
        amount=Decimal("12500.75"),
    )
    p = {
        "d": d.desk,
        "s": s,
        "owner": d.owner,
        "approver": d.approver,
        "group": d.group,
        "req": d.requester,
        "emp": d.employee,
        "cs": d.change_set,
        "dec": d.decision,
        "fil": d.file,
        "amt": d.amount,
        "instr": json.dumps(
            [
                {
                    "by": {"kind": "person", "id": d.instructor, "display_name": "مریم"},
                    "quote": "فاکتور ۱۲۳ را ثبت کن",
                    "at": "2026-03-15T09:12:00+04:00",
                }
            ],
            ensure_ascii=False,
        ),
        "sha_a": "a" * 64,
        "sha_b": "b" * 64,
    }
    stmts = [
        "INSERT INTO forge_instances (id, name, base_url) VALUES ('fgi_' || :s, 'forge-1', 'http://forge.internal')",
        "INSERT INTO desks (id, name, state, created_by_id, forge_instance_id, single_approver) "
        "VALUES (:d, 'میز خرید ' || :s, 'active', :owner, 'fgi_' || :s, false)",
        "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES "
        "(:d, 'user', :owner, 'owner'), (:d, 'user', :approver, 'approver'), (:d, 'group', :group, 'member')",
        "INSERT INTO desk_folders (id, desk_id, path, nc_file_id, access, kind, attached_by_kind, attached_by_id) "
        "VALUES ('fld_' || :s, :d, 'Books', 1001, 'write', 'attached', 'person', :owner)",
        "INSERT INTO employees (id, desk_id, role, display_name, model_alias) "
        "VALUES (:emp, :d, 'bookkeeper', 'حسابدار', 'build')",
        "INSERT INTO files (id, desk_id, folder_id, nc_file_id, path, name) "
        "VALUES (:fil, :d, 'fld_' || :s, 1002, 'Books/خرید.xlsx', 'خرید.xlsx')",
        "INSERT INTO file_versions (id, desk_id, file_id, sha256, size, modified_at) VALUES "
        "('fv_a' || :s, :d, :fil, :sha_a, 10, now()), ('fv_b' || :s, :d, :fil, :sha_b, 11, now())",
        "INSERT INTO workbook_models (desk_id, file_id, state) VALUES (:d, :fil, 'active')",
        "INSERT INTO model_versions (id, desk_id, file_id, file_version_id, version_no, model, created_by_id) "
        "VALUES ('mv_' || :s, :d, :fil, 'fv_a' || :s, 1, '{}', 'onboard')",
        "INSERT INTO model_rules (desk_id, model_version_id, rule_id, kind, rule) "
        "VALUES (:d, 'mv_' || :s, 'rul_' || :s, 'row_arithmetic', '{}')",
        "INSERT INTO extractions (id, desk_id, file_id, document_sha256, doc_type, status, pipeline_version, "
        "extraction) VALUES ('ext_' || :s, :d, :fil, :sha_b, 'invoice', 'complete', 'p1', '{}')",
        "INSERT INTO extraction_fields (desk_id, extraction_id, name, status, value_raw, amount, field) "
        "VALUES (:d, 'ext_' || :s, 'total', 'accepted', '۱۲٬۵۰۰٫۷۵', :amt, '{}')",
        "INSERT INTO change_sets (id, desk_id, state, title, task_type, maker_kind, maker_id, on_behalf_of_id, "
        "instructions, max_amount, document) VALUES (:cs, :d, 'waiting_approval', 'ردیف جدید', 'invoice_entry', "
        "'ai_employee', :emp, :req, CAST(:instr AS jsonb), :amt, '{}')",
        "INSERT INTO change_ops (desk_id, change_set_id, op_index, kind, file_id, op) "
        "VALUES (:d, :cs, 0, 'append_rows', :fil, '{}')",
        "INSERT INTO impact_reports (id, desk_id, change_set_id, report) VALUES ('imp_' || :s, :d, :cs, '{}')",
        "INSERT INTO check_results (id, desk_id, change_set_id, step, ok, result) "
        "VALUES ('chk_' || :s, :d, :cs, 'proof', true, '{}')",
        "INSERT INTO decisions (id, desk_id, kind, title, tier, amount, change_set_id, approvals_required, "
        "requires_typed_figure, key_figure_expected, escalate_at) VALUES (:dec, :d, 'change_approval', "
        "'{\"key\": \"decision.change_approval\"}', 'T3', :amt, :cs, 2, true, :amt, now() + interval '1 day')",
        "INSERT INTO approvals (desk_id, decision_id, change_set_id, approver_id, verdict, maker_id) "
        "VALUES (:d, :dec, :cs, :approver, 'approve', 'ignored')",
        "INSERT INTO findings (id, desk_id, key, source, severity, title, subject, opened_by_kind, opened_by_id) "
        "VALUES ('fnd_' || :s, :d, 'row_arithmetic:' || :s, 'rule_exception', 'high', '{}', '{}', 'service', 'w2')",
        "INSERT INTO human_changes (id, desk_id, file_id, from_version_id, to_version_id, by_id, at, document) "
        "VALUES ('hch_' || :s, :d, :fil, 'fv_a' || :s, 'fv_b' || :s, :owner, now(), '{}')",
        "INSERT INTO aliases (desk_id, kind, match_key, as_written, canonical, source) "
        "VALUES (:d, 'supplier', 'k' || :s, 'شركة ألف', 'شرکت الف', 'person')",
        "INSERT INTO autonomy_levels (desk_id, file_id, task_type, set_by_kind, set_by_id) "
        "VALUES (:d, :fil, 'invoice_entry', 'service', 'svc')",
        "INSERT INTO shadow_comparisons (id, desk_id, file_id, task_type, match, compared, agreed, document) "
        "VALUES ('shc_' || :s, :d, :fil, 'invoice_entry', 'matched', 3, 2, '{}')",
        "INSERT INTO eval_examples (id, desk_id, source, strength, task, document) "
        "VALUES ('evx_' || :s, :d, 'rejection', 'strong', 'book_value', '{}')",
        "INSERT INTO mutation_runs (desk_id, source_change_set_id, mutation_kind) VALUES (:d, :cs, 'factor_of_ten')",
        "INSERT INTO canaries (desk_id, decision_id, planted_for_id, mutation_kind) "
        "VALUES (:d, :dec, :approver, 'swapped_digits')",
        "INSERT INTO jobs (desk_id, kind) VALUES (:d, 'seed.noop')",
    ]
    for sql in stmts:
        conn.execute(text(sql), p)
    return d


def insert_desk(conn: Connection, label: str = "q") -> str:
    """A bare desk (for queue tests)."""
    desk = f"dsk_{label}{new_suffix()}"
    conn.execute(
        text("INSERT INTO desks (id, name, state, created_by_id) VALUES (:d, 'میز', 'active', 'u-owner')"),
        {"d": desk},
    )
    return desk

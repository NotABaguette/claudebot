"""S3 audit chain: hash rule, payloads, tamper detection, concurrency, signed checkpoints.

Back-ends: in-memory and SQLite always; PostgreSQL against a throwaway local server started from the
``initdb``/``pg_ctl`` binaries when they exist and the environment lets PostgreSQL create its shared
memory (skipped with the reason otherwise).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from desk.interfaces import AuditChainBroken, AuditLog
from desk.store.audit import (
    EVENT_DATA_KEYS,
    GENESIS_HASH,
    POSTGRES_DDL,
    SQLITE_DDL,
    AuditConfigError,
    AuditPayloadError,
    CheckpointSigner,
    CheckpointVerifier,
    MemoryAuditLog,
    PostgresAuditLog,
    SqliteAuditLog,
    StoredRow,
    canonical_event_json,
    checkpoint_document,
    entry_hash,
    load_checkpoint,
)
from desk.store.evidence import FsEvidenceStore
from desk.types import AuditEntry, Checkpoint, Event, EventType

crypto = pytest.importorskip("cryptography")
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

DESK_DIR = Path(__file__).resolve().parents[1]
T0 = dt.datetime(2026, 3, 15, 10, 2, 11, tzinfo=dt.timezone(dt.timedelta(hours=4)))


def ev(i: int = 1, **data: Any) -> Event:
    return Event(
        id=f"evt_{i:06d}{uuid.uuid4().hex[:8]}",
        seq=i,
        type=EventType.change_set_state_changed,
        at=T0 + dt.timedelta(seconds=i),
        desk_id="dsk_purchasing",
        actor={"kind": "ai_employee", "id": "emp_hesab", "display_name": "حسابدار"},
        subject={"kind": "change_set", "id": f"cs_{i}"},
        data=data
        or {"from_state": "validating", "to_state": "waiting_approval", "tier": "t2", "reasons": []},
    )


def new_signer(key_id: str = "desk-audit-2026") -> CheckpointSigner:
    return CheckpointSigner(key_id, Ed25519PrivateKey.generate())


def verifier_for(*signers: CheckpointSigner) -> CheckpointVerifier:
    return CheckpointVerifier.from_pems({s.key_id: s.public_key_pem() for s in signers})


# ---------------------------------------------------------------------------
# PostgreSQL throwaway server
# ---------------------------------------------------------------------------


class _Pg:
    def __init__(self, socket_dir: str) -> None:
        self.socket_dir = socket_dir

    def conninfo(self, db: str = "postgres") -> str:
        return f"host={self.socket_dir} dbname={db} user=postgres"


@pytest.fixture(scope="session")
def pg_server() -> Iterator[_Pg]:
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not initdb or not pg_ctl:
        pytest.skip("PostgreSQL binaries (initdb, pg_ctl) are not installed; SQLite covers the logic")
    base = tempfile.mkdtemp(prefix="pg")
    if len(base) > 80:
        pytest.skip(f"temporary directory {base} is too long for a Unix socket path")
    data = os.path.join(base, "data")
    init = subprocess.run(
        [initdb, "-D", data, "-A", "trust", "-U", "postgres", "--no-locale", "-E", "UTF8"],
        capture_output=True,
        text=True,
    )
    if init.returncode != 0:
        shutil.rmtree(base, ignore_errors=True)
        last = (init.stderr or init.stdout).strip().splitlines()[-3:]
        pytest.skip(f"cannot start a throwaway PostgreSQL here (initdb failed: {' | '.join(last)})")
    opts = f"-c listen_addresses='' -k {base} -c fsync=off -c max_connections=60"
    start = subprocess.run(
        [pg_ctl, "-D", data, "-o", opts, "-l", os.path.join(base, "log"), "-w", "start"],
        capture_output=True,
        text=True,
    )
    if start.returncode != 0:
        shutil.rmtree(base, ignore_errors=True)
        pytest.skip(f"cannot start a throwaway PostgreSQL here: {start.stderr.strip()[-300:]}")
    try:
        yield _Pg(base)
    finally:
        subprocess.run([pg_ctl, "-D", data, "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def pg_db(pg_server: _Pg) -> Iterator[str]:
    import psycopg

    name = f"t_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(pg_server.conninfo(), autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name}")
    yield pg_server.conninfo(name)
    with psycopg.connect(pg_server.conninfo(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")


# ---------------------------------------------------------------------------
# Back-end fixture and a tamper hand for each (an attacker with direct storage access)
# ---------------------------------------------------------------------------


class Hand:
    """Reads all rows and writes a modified list back, bypassing the log and its triggers."""

    def __init__(self, get: Callable[[], list[StoredRow]], put: Callable[[list[StoredRow]], None]):
        self.get = get
        self.put = put

    def edit(self, fn: Callable[[list[StoredRow]], list[StoredRow]]) -> None:
        self.put(fn(self.get()))


def memory_hand(log: MemoryAuditLog) -> Hand:
    def put(rows: list[StoredRow]) -> None:
        log._data = list(rows)

    return Hand(lambda: list(log._data), put)


def sqlite_hand(log: SqliteAuditLog) -> Hand:
    def get() -> list[StoredRow]:
        with sqlite3.connect(log.path) as c:
            return [
                StoredRow(*r)
                for r in c.execute("SELECT seq, prev_hash, hash, event_json FROM audit_chain ORDER BY seq")
            ]

    def put(rows: list[StoredRow]) -> None:
        c = sqlite3.connect(log.path, isolation_level=None)
        for t in ("audit_chain_no_update", "audit_chain_no_delete", "audit_chain_link"):
            c.execute(f"DROP TRIGGER {t}")
        c.execute("DELETE FROM audit_chain")
        c.executemany(
            "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (?, ?, ?, ?)",
            [(r.seq, r.prev_hash, r.hash, r.event_json) for r in rows],
        )
        c.executescript(SQLITE_DDL)
        c.close()

    return Hand(get, put)


def pg_hand(conninfo: str) -> Hand:
    import psycopg

    def get() -> list[StoredRow]:
        with psycopg.connect(conninfo) as c:
            rows = c.execute("SELECT seq, prev_hash, hash, event_json FROM audit_chain ORDER BY seq")
            return [StoredRow(*r) for r in rows]

    def put(rows: list[StoredRow]) -> None:
        with psycopg.connect(conninfo) as c:  # superuser: can switch user triggers off
            c.execute("ALTER TABLE audit_chain DISABLE TRIGGER USER")
            c.execute("DELETE FROM audit_chain")
            with c.cursor() as cur:
                cur.executemany(
                    "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (%s, %s, %s, %s)",
                    [(r.seq, r.prev_hash, r.hash, r.event_json) for r in rows],
                )
            c.execute("ALTER TABLE audit_chain ENABLE TRIGGER USER")

    return Hand(get, put)


@pytest.fixture(params=["memory", "sqlite", "postgres"])
def backend(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Any, Hand]:
    kw = {"signer": new_signer(), "evidence": FsEvidenceStore(tmp_path / "evidence")}
    if request.param == "memory":
        log = MemoryAuditLog(**kw)
        return log, memory_hand(log)
    if request.param == "sqlite":
        log = SqliteAuditLog(tmp_path / "audit.db", **kw)
        return log, sqlite_hand(log)
    conninfo = request.getfixturevalue("pg_db")
    log = PostgresAuditLog(conninfo, install=True, **kw)
    return log, pg_hand(conninfo)


def filled(backend: tuple[Any, Hand], n: int = 10) -> tuple[Any, Hand]:
    log, hand = backend
    for i in range(1, n + 1):
        assert log.append(ev(i)) == i
    return log, hand


def rehash_from(rows: list[StoredRow], start_index: int) -> list[StoredRow]:
    """Recompute hashes from ``start_index`` on, as a careful attacker would."""
    out = list(rows)
    for i in range(start_index, len(out)):
        prev = GENESIS_HASH if i == 0 else out[i - 1].hash
        r = out[i]
        out[i] = StoredRow(i + 1, prev, entry_hash(prev, r.event_json.encode()), r.event_json)
    return out


def edited_json(row: StoredRow, **data: Any) -> str:
    event = Event.model_validate_json(row.event_json)
    event = event.model_copy(update={"data": {**event.data, **data}})
    return canonical_event_json(event).decode()


# ---------------------------------------------------------------------------
# Hash rule and payloads
# ---------------------------------------------------------------------------


def test_hash_rule_is_exactly_the_contract() -> None:
    e = ev(1)
    canonical = json.dumps(
        e.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    assert canonical_event_json(e) == canonical
    assert "حسابدار".encode() in canonical  # ensure_ascii=False: Persian stays as UTF-8
    assert (
        entry_hash(GENESIS_HASH, canonical) == hashlib.sha256(GENESIS_HASH.encode() + canonical).hexdigest()
    )
    assert GENESIS_HASH == "0" * 64
    with pytest.raises(ValueError):
        entry_hash("A" * 64, canonical)


def test_first_entry_links_to_genesis_and_entries_are_contract_shapes() -> None:
    log = MemoryAuditLog()
    log.append(ev(1))
    log.append(ev(2))
    entries = list(log.entries())
    assert [e.seq for e in entries] == [1, 2]
    assert entries[0].prev_hash == GENESIS_HASH
    assert entries[1].prev_hash == entries[0].hash
    for e in entries:
        AuditEntry.model_validate(e.model_dump(mode="json"))
        assert e.hash == entry_hash(e.prev_hash, canonical_event_json(e.event))


def test_every_event_type_has_agreed_keys() -> None:
    assert set(EVENT_DATA_KEYS) == set(EventType)


VALID_PAYLOADS: dict[EventType, dict[str, Any]] = {
    EventType.feedback_created: {"feedback_id": "fbk_01", "kind": "bug", "screen": "decisions"},
    EventType.system_updated: {
        "from_version": "1.0.0",
        "to_version": "1.1.0",
        "alembic_head": "0006_one_package",
        "rolled_back": False,
    },
    EventType.system_migrated: {
        "from_edition": "one_package",
        "to_edition": "enterprise",
        "files": 10,
        "versions": 12,
    },
    EventType.change_set_created: {"task_type": "invoice_entry", "files": ["fil_a", "fil_b"], "ops": 3},
    EventType.change_set_state_changed: {
        "from_state": "validating",
        "to_state": "rejected_by_checks",
        "tier": None,
        "reasons": ["confirmed_rule_violated", "missing_evidence"],
    },
    EventType.decision_created: {
        "kind": "change_approval",
        "status": "open",
        "tier": "t3",
        "escalation_level": 0,
    },
    EventType.decision_updated: {
        "kind": "change_approval",
        "status": "approved",
        "tier": "t3",
        "escalation_level": 1,
    },
    EventType.finding_opened: {"source": "rule", "severity": "high", "status": "open", "rule_id": "rul_ab12"},
    EventType.finding_updated: {"source": "rule", "severity": "high", "status": "closed", "rule_id": None},
    EventType.file_version_added: {
        "file_id": "fil_a",
        "version_id": "fv_2",
        "by_ai": True,
        "change_set_id": "cs_1",
    },
    EventType.human_change_recorded: {
        "file_id": "fil_a",
        "cells": 4,
        "overwrote_ai": False,
        "structural": False,
    },
    EventType.onboarding_progress: {"file_id": "fil_a", "stage": "rules", "progress": 100, "error": None},
    EventType.model_version_saved: {
        "file_id": "fil_a",
        "model_version_id": "mv_1",
        "classification": "rows_only",
    },
    EventType.model_item_reviewed: {
        "model_version_id": "mv_1",
        "entity": "rule",
        "item_id": "rul_1",
        "status": "confirmed",
    },
    EventType.autonomy_changed: {
        "file_id": "fil_a",
        "task_type": "invoice_entry",
        "from_level": "L2",
        "to_level": 1,
        "reason": "after_the_fact_error",
    },
    EventType.employee_activity: {"employee_id": "emp_hesab", "activity": "proposed", "run_id": "run_9"},
    EventType.extraction_completed: {"extraction_id": "ext_1", "status": "accepted", "doc_type": "invoice"},
    EventType.work_item_changed: {"item_id": "itm_1", "kind": "invoice", "status": "done"},
    EventType.desk_changed: {"change": "folders"},
    EventType.audit_checkpoint: {"seq": 1842, "root_hash": "a" * 64},
}


@pytest.mark.parametrize("etype", list(EventType))
def test_valid_payload_per_type_is_accepted(etype: EventType) -> None:
    log = MemoryAuditLog()
    log.append(ev(1).model_copy(update={"type": etype, "data": VALID_PAYLOADS[etype]}))
    assert log.verify().ok


BAD_PAYLOADS = [
    (EventType.change_set_created, {"ops": True}),  # bool is not a count
    (EventType.change_set_created, {"ops": -1}),
    (EventType.change_set_created, {"note": "free text"}),  # unknown key
    (EventType.change_set_state_changed, {"reasons": ["not_a_code"]}),
    (EventType.onboarding_progress, {"progress": 101}),
    (EventType.onboarding_progress, {"progress": "50"}),
    (EventType.human_change_recorded, {"overwrote_ai": 1}),
    (EventType.employee_activity, {"activity": "dancing"}),
    (EventType.desk_changed, {"change": "everything"}),
    (EventType.audit_checkpoint, {"root_hash": "../../x"}),
    (EventType.audit_checkpoint, {"seq": 0}),
    (EventType.autonomy_changed, {"reason": "because"}),
    (EventType.finding_opened, {"rule_id": "x" * 600}),  # labels only, never document text
    (EventType.change_set_created, {"files": "fil_a"}),
]


@pytest.mark.parametrize(("etype", "data"), BAD_PAYLOADS)
def test_bad_payloads_are_refused(etype: EventType, data: dict[str, Any]) -> None:
    log = MemoryAuditLog()
    with pytest.raises(AuditPayloadError):
        log.append(ev(1).model_copy(update={"type": etype, "data": data}))
    assert log.head() is None


def test_nested_payload_is_refused_by_the_contract() -> None:
    with pytest.raises(ValueError):
        ev(1, from_state={"nested": 1})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Shared back-end suite
# ---------------------------------------------------------------------------


def test_conforms_to_the_frozen_protocol(backend: tuple[Any, Hand]) -> None:
    assert isinstance(backend[0], AuditLog)


def test_append_returns_consecutive_seqs_and_verifies(backend: tuple[Any, Hand]) -> None:
    log, _ = filled(backend, 10)
    assert log.head()[0] == 10
    result = log.verify()
    assert (result.ok, result.checked, result.first_bad_seq) == (True, 10, None)
    assert log.verify(4, 7).checked == 4
    assert log.verify(10, 10).ok


def test_empty_chain_verifies(backend: tuple[Any, Hand]) -> None:
    log, _ = backend
    assert log.verify().ok
    assert log.head() is None


def test_verify_rejects_bad_ranges(backend: tuple[Any, Hand]) -> None:
    log, _ = filled(backend, 2)
    with pytest.raises(ValueError):
        log.verify(0)
    with pytest.raises(ValueError):
        log.verify(3, 2)
    assert log.verify(1, 5).first_bad_seq == 3  # asked for rows that do not exist


def _edit_data(rows: list[StoredRow]) -> list[StoredRow]:
    rows[4] = replace(rows[4], event_json=edited_json(rows[4], to_state="approved"))
    return rows


def _edit_and_rehash_row(rows: list[StoredRow]) -> list[StoredRow]:
    r = rows[4]
    new_json = edited_json(r, to_state="approved")
    rows[4] = replace(r, event_json=new_json, hash=entry_hash(r.prev_hash, new_json.encode()))
    return rows


def _non_canonical(rows: list[StoredRow]) -> list[StoredRow]:
    rows[4] = replace(rows[4], event_json=json.dumps(json.loads(rows[4].event_json), indent=1))
    return rows


def _edit_hash(rows: list[StoredRow]) -> list[StoredRow]:
    rows[4] = replace(rows[4], hash="f" * 64)
    return rows


def _edit_prev(rows: list[StoredRow]) -> list[StoredRow]:
    rows[4] = replace(rows[4], prev_hash="e" * 64)
    return rows


def _delete_middle(rows: list[StoredRow]) -> list[StoredRow]:
    del rows[4]
    return rows


def _delete_first(rows: list[StoredRow]) -> list[StoredRow]:
    return rows[1:]


def _swap_contents(rows: list[StoredRow]) -> list[StoredRow]:
    a, b = rows[3], rows[4]
    rows[3] = StoredRow(4, b.prev_hash, b.hash, b.event_json)
    rows[4] = StoredRow(5, a.prev_hash, a.hash, a.event_json)
    return rows


def _swap_seqs(rows: list[StoredRow]) -> list[StoredRow]:
    rows[3], rows[4] = replace(rows[4], seq=4), replace(rows[3], seq=5)
    return rows


def _insert_forged(rows: list[StoredRow]) -> list[StoredRow]:
    forged = canonical_event_json(
        ev(99, from_state="approved", to_state="applied", tier="t0", reasons=[])
    ).decode()
    prev = rows[4].hash
    new = StoredRow(6, prev, entry_hash(prev, forged.encode()), forged)
    shifted = [replace(r, seq=r.seq + 1) for r in rows[5:]]
    return [*rows[:5], new, *shifted]


def _replace_with_genesis(rows: list[StoredRow]) -> list[StoredRow]:
    r = rows[4]
    rows[4] = replace(r, prev_hash=GENESIS_HASH, hash=entry_hash(GENESIS_HASH, r.event_json.encode()))
    return rows


TAMPERS = {
    "edit_event": (_edit_data, 5),
    "edit_event_and_its_hash": (_edit_and_rehash_row, 6),  # the next row's link breaks
    "non_canonical_rewrite": (_non_canonical, 5),
    "edit_hash": (_edit_hash, 5),
    "edit_prev_hash": (_edit_prev, 5),
    "delete_middle": (_delete_middle, 5),
    "delete_first": (_delete_first, 1),
    "reorder_contents": (_swap_contents, 4),
    "reorder_seqs": (_swap_seqs, 4),
    "insert_forged_row": (_insert_forged, 7),  # forged row 6 links to 5; old row 6 (now 7) does not
    "relink_to_genesis": (_replace_with_genesis, 5),
}


@pytest.mark.parametrize("tamper", list(TAMPERS))
def test_verify_detects_tampering_and_names_the_first_bad_seq(backend: tuple[Any, Hand], tamper: str) -> None:
    log, hand = filled(backend, 10)
    fn, first_bad = TAMPERS[tamper]
    hand.edit(fn)
    result = log.verify()
    assert not result.ok
    assert result.first_bad_seq == first_bad
    with pytest.raises(AuditChainBroken):
        log.verify_or_raise()


def test_range_verification_uses_the_previous_row_as_anchor(backend: tuple[Any, Hand]) -> None:
    log, hand = filled(backend, 10)
    hand.edit(_edit_hash)  # row 5's hash, which row 6 links to
    assert log.verify(6, 10).first_bad_seq == 6
    assert log.verify(7, 10).ok
    hand.edit(lambda rows: [r for r in rows if r.seq != 5])
    assert log.verify(6).first_bad_seq == 5  # anchor missing


def test_tail_truncation_needs_a_checkpoint(backend: tuple[Any, Hand]) -> None:
    log, hand = filled(backend, 10)
    cp = log.checkpoint()  # covers seq 10; the checkpoint event is seq 11
    hand.edit(lambda rows: rows[:8])
    assert log.verify().ok  # a chain alone cannot see a missing tail
    result = log.verify_checkpoint(cp, verifier_for(log.signer))
    assert (result.ok, result.first_bad_seq) == (False, 9)


def test_consistent_rewrite_is_caught_by_the_checkpoint(backend: tuple[Any, Hand]) -> None:
    log, hand = filled(backend, 10)
    cp = log.checkpoint()
    hand.edit(lambda rows: rehash_from(_edit_data(rows), 4))
    assert log.verify().ok  # every link recomputed
    result = log.verify_checkpoint(cp, verifier_for(log.signer))
    assert not result.ok
    assert result.first_bad_seq == 10


def test_concurrent_appenders_keep_the_chain_unbroken(backend: tuple[Any, Hand]) -> None:
    log, _ = backend
    errors: list[BaseException] = []
    seqs: list[int] = []
    lock = threading.Lock()
    barrier = threading.Barrier(20)

    def worker(w: int) -> None:
        try:
            barrier.wait()
            for k in range(10):
                s = log.append(ev(w * 100 + k))
                with lock:
                    seqs.append(s)
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(w,)) for w in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors[:3]
    assert sorted(seqs) == list(range(1, 201))
    result = log.verify()
    assert (result.ok, result.checked) == (True, 200)


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------


def test_checkpoint_is_signed_stored_write_once_and_audited(backend: tuple[Any, Hand]) -> None:
    log, _ = filled(backend, 5)
    head_seq, head_hash = log.head()
    cp = log.checkpoint()
    assert (cp.seq, cp.root_hash, cp.key_id) == (head_seq, head_hash, "desk-audit-2026")
    assert cp.at.tzinfo is not None
    assert verifier_for(log.signer).verify(cp)
    # in the evidence store, verifiable from there
    assert cp.evidence_sha256 is not None
    assert log.evidence.stat(cp.evidence_sha256).kind == "audit_checkpoint"
    stored = load_checkpoint(log.evidence, cp.evidence_sha256)
    assert stored == cp
    assert verifier_for(log.signer).verify(stored)
    # an audit.checkpoint event follows, and the chain still verifies
    last = list(log.entries())[-1]
    assert last.event.type == EventType.audit_checkpoint
    assert last.event.data == {"seq": head_seq, "root_hash": head_hash}
    assert last.event.subject.id == cp.evidence_sha256
    assert log.verify().ok
    assert log.verify_checkpoint(cp, verifier_for(log.signer)).ok
    Checkpoint.model_validate(cp.model_dump(mode="json"))


def test_checkpoint_refuses_to_sign_a_broken_chain(backend: tuple[Any, Hand]) -> None:
    log, hand = filled(backend, 5)
    hand.edit(_edit_hash)
    with pytest.raises(AuditChainBroken):
        log.checkpoint()


def test_checkpoint_of_an_empty_chain_is_refused(tmp_path: Path) -> None:
    log = MemoryAuditLog(signer=new_signer(), evidence=FsEvidenceStore(tmp_path))
    with pytest.raises(AuditChainBroken):
        log.checkpoint()


def test_checkpoint_needs_signer_and_evidence() -> None:
    log = MemoryAuditLog()
    log.append(ev(1))
    with pytest.raises(AuditConfigError):
        log.checkpoint()


def _signed(tmp_path: Path, signer: CheckpointSigner | None = None) -> tuple[MemoryAuditLog, Checkpoint]:
    log = MemoryAuditLog(signer=signer or new_signer(), evidence=FsEvidenceStore(tmp_path / "ev"))
    for i in range(3):
        log.append(ev(i))
    return log, log.checkpoint()


@pytest.mark.parametrize(
    "change",
    [
        {"seq": 2},
        {"root_hash": "b" * 64},
        {"at": T0},
        {"signature": base64.b64encode(b"\x00" * 64).decode()},
        {"signature": "not base64!"},
        {"key_id": "someone-else"},
    ],
)
def test_altered_checkpoint_does_not_verify(tmp_path: Path, change: dict[str, Any]) -> None:
    log, cp = _signed(tmp_path)
    forged = cp.model_copy(update=change)
    assert not verifier_for(log.signer).verify(forged)
    with pytest.raises(AuditChainBroken):
        log.verify_checkpoint(forged, verifier_for(log.signer))


def test_checkpoint_signed_by_another_key_does_not_verify(tmp_path: Path) -> None:
    _, cp = _signed(tmp_path)
    impostor = new_signer()  # same key id, different key
    assert not verifier_for(impostor).verify(cp)


def test_key_rotation_keeps_old_checkpoints_verifiable(tmp_path: Path) -> None:
    old, new = new_signer("desk-audit-2026"), new_signer("desk-audit-2027")
    log = MemoryAuditLog(signer=old, evidence=FsEvidenceStore(tmp_path / "ev"))
    log.append(ev(1))
    cp_old = log.checkpoint()
    log.signer = new  # rotation: new checkpoints use the new key
    log.append(ev(2))
    cp_new = log.checkpoint()
    assert (cp_old.key_id, cp_new.key_id) == ("desk-audit-2026", "desk-audit-2027")
    both = verifier_for(old, new)
    assert both.verify(cp_old) and both.verify(cp_new)
    assert log.verify_checkpoint(cp_old, both).ok and log.verify_checkpoint(cp_new, both).ok
    only_new = verifier_for(new)
    assert not only_new.verify(cp_old)
    assert only_new.verify(cp_new)


def test_corrupted_checkpoint_object_is_refused_by_the_evidence_store(tmp_path: Path) -> None:
    log, cp = _signed(tmp_path)
    path = log.evidence._path(cp.evidence_sha256)
    os.chmod(path, 0o644)
    path.write_bytes(path.read_bytes().replace(b'"seq":', b'"seq": '))
    from desk.interfaces import EvidenceIntegrityError

    with pytest.raises(EvidenceIntegrityError):
        load_checkpoint(log.evidence, cp.evidence_sha256)


def test_checkpoint_document_excludes_its_own_hash(tmp_path: Path) -> None:
    _, cp = _signed(tmp_path)
    doc = json.loads(checkpoint_document(cp))
    assert "evidence_sha256" not in doc
    assert hashlib.sha256(checkpoint_document(cp)).hexdigest() == cp.evidence_sha256


# ---------------------------------------------------------------------------
# Key configuration
# ---------------------------------------------------------------------------


def _write_key(path: Path, key: Any, password: bytes | None = None) -> None:
    enc = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc))


def test_signer_and_verifier_from_configuration(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    _write_key(tmp_path / "signing.pem", key, b"vault-secret")
    (tmp_path / "pw").write_bytes(b"vault-secret\n")
    signer = CheckpointSigner.from_config(
        {
            "DESK_AUDIT_SIGNING_KEY_FILE": str(tmp_path / "signing.pem"),
            "DESK_AUDIT_SIGNING_KEY_ID": "desk-audit-2026",
            "DESK_AUDIT_SIGNING_KEY_PASSWORD_FILE": str(tmp_path / "pw"),
        }
    )
    pub = tmp_path / "pub"
    pub.mkdir()
    (pub / "desk-audit-2026.pem").write_bytes(signer.public_key_pem())
    (pub / "desk-audit-2025.pem").write_bytes(new_signer().public_key_pem())
    verifier = CheckpointVerifier.from_config({"DESK_AUDIT_PUBLIC_KEYS_DIR": str(pub)})
    assert verifier.key_ids == {"desk-audit-2025", "desk-audit-2026"}
    _, cp = _signed(tmp_path, signer)
    assert verifier.verify(cp)


@pytest.mark.parametrize(
    "env",
    [{}, {"DESK_AUDIT_SIGNING_KEY_FILE": "/nonexistent"}, {"DESK_AUDIT_SIGNING_KEY_ID": "k"}],
)
def test_signer_needs_configuration(env: dict[str, str]) -> None:
    with pytest.raises(AuditConfigError):
        CheckpointSigner.from_config(env)


def test_verifier_needs_configuration(tmp_path: Path) -> None:
    with pytest.raises(AuditConfigError):
        CheckpointVerifier.from_config({})
    with pytest.raises(AuditConfigError):
        CheckpointVerifier.from_config({"DESK_AUDIT_PUBLIC_KEYS_DIR": str(tmp_path)})


def test_non_ed25519_and_bad_key_ids_are_refused(tmp_path: Path) -> None:
    from cryptography.hazmat.primitives.asymmetric import ec

    other = ec.generate_private_key(ec.SECP256R1())
    _write_key(tmp_path / "ec.pem", other)
    with pytest.raises(AuditConfigError):
        CheckpointSigner.from_pem("k1", (tmp_path / "ec.pem").read_bytes())
    with pytest.raises(AuditConfigError):
        CheckpointSigner.from_pem("k1", b"-----BEGIN PRIVATE KEY-----\nnope\n-----END PRIVATE KEY-----\n")
    for bad in ["../evil", "", "a b", "x" * 65]:
        with pytest.raises(AuditConfigError):
            CheckpointSigner(bad, Ed25519PrivateKey.generate())


def test_no_key_material_is_hardcoded() -> None:
    source = (DESK_DIR / "desk" / "store" / "audit.py").read_text()
    assert "PRIVATE KEY-----" not in source
    assert "from_private_bytes" not in source


# ---------------------------------------------------------------------------
# SQLite and PostgreSQL storage rules
# ---------------------------------------------------------------------------


def test_sqlite_triggers_reject_update_delete_and_broken_links(tmp_path: Path) -> None:
    log = SqliteAuditLog(tmp_path / "a.db")
    log.append(ev(1))
    log.append(ev(2))
    c = sqlite3.connect(log.path)
    for stmt in (
        "UPDATE audit_chain SET event_json = '{}' WHERE seq = 1",
        "DELETE FROM audit_chain WHERE seq = 2",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            c.execute(stmt)
    with pytest.raises(sqlite3.IntegrityError, match="continue the chain"):
        c.execute(
            "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (5, ?, ?, '{}')",
            ("a" * 64, "b" * 64),
        )
    with pytest.raises(sqlite3.IntegrityError, match="continue the chain"):
        c.execute(
            "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (3, ?, ?, '{}')",
            ("a" * 64, "b" * 64),
        )
    c.close()
    assert log.verify().ok


def test_migration_file_matches_the_ddl() -> None:
    assert (DESK_DIR / "migrations" / "s3_audit_chain.sql").read_text() == POSTGRES_DDL


def test_postgres_rules(pg_db: str) -> None:
    import psycopg
    from psycopg import errors

    log = PostgresAuditLog(pg_db, install=True)
    PostgresAuditLog(pg_db, install=True)  # the migration is idempotent
    log.append(ev(1))
    log.append(ev(2))
    head_seq, head_hash = log.head()
    with psycopg.connect(pg_db, autocommit=True) as c:
        # triggers stop even the owner
        for stmt in (
            "UPDATE audit_chain SET event_json = '{}' WHERE seq = 1",
            "DELETE FROM audit_chain WHERE seq = 2",
            "TRUNCATE audit_chain",
        ):
            with pytest.raises(errors.InsufficientPrivilege, match="append-only"):
                c.execute(stmt)
        # the database recomputes the link: wrong seq, prev_hash or hash are refused
        good_json = canonical_event_json(ev(3)).decode()
        for seq, prev, digest in (
            (5, head_hash, entry_hash(head_hash, good_json.encode())),
            (3, "a" * 64, entry_hash("a" * 64, good_json.encode())),
            (3, head_hash, "c" * 64),
        ):
            with pytest.raises(errors.CheckViolation, match="continue the chain"):
                c.execute(
                    "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (%s, %s, %s, %s)",
                    (seq, prev, digest, good_json),
                )
        # the insert-only role has no UPDATE or DELETE privilege at all
        c.execute("SET ROLE desk_audit_writer")
        for stmt in ("UPDATE audit_chain SET seq = seq", "DELETE FROM audit_chain", "TRUNCATE audit_chain"):
            with pytest.raises(errors.InsufficientPrivilege):
                c.execute(stmt)
        assert c.execute("SELECT count(*) FROM audit_chain").fetchone()[0] == 2
        c.execute(
            "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (%s, %s, %s, %s)",
            (head_seq + 1, head_hash, entry_hash(head_hash, good_json.encode()), good_json),
        )
        # a temporary table of the same name cannot stand in for the real one inside the link check:
        # the shadow claims the head is seq 3 with a made-up hash, so a forged seq 4 linked to that
        # hash (not to the real head) would otherwise be accepted
        c.execute("CREATE TEMP TABLE audit_chain (seq bigint, hash char(64))")
        fake = "f" * 64
        c.execute("INSERT INTO pg_temp.audit_chain VALUES (3, %s)", (fake,))
        forged = '{"forged":true}'
        with pytest.raises(errors.CheckViolation, match="continue the chain"):
            c.execute(
                "INSERT INTO public.audit_chain (seq, prev_hash, hash, event_json) VALUES (4, %s, %s, %s)",
                (fake, entry_hash(fake, forged.encode()), forged),
            )
        c.execute("DROP TABLE pg_temp.audit_chain")
        c.execute("RESET ROLE")
    assert log.verify().checked == 3

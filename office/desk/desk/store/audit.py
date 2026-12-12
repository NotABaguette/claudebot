"""S3 audit chain: append-only, hash-linked, with signed checkpoints in the evidence store.

Hash rule (office/contracts/README.md, decision 9)::

    canonical(event) = json.dumps(event.model_dump(mode="json"), sort_keys=True,
                                  separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    hash(seq)        = sha256(prev_hash || canonical(event))      prev_hash(1) = "0" * 64

``prev_hash`` enters the digest as its 64 lowercase hex characters in ASCII (the form stored in
``AuditEntry.prev_hash``). Rows store the canonical event text verbatim, so verification re-hashes
the exact bytes and also checks they are still canonical.

Back-ends (one shared core, ``_HashChainLog``):

``PostgresAuditLog``
    Production. Table ``audit_chain`` (DDL in ``POSTGRES_DDL``, also committed as
    ``migrations/s3_audit_chain.sql``): triggers reject UPDATE, DELETE and TRUNCATE for every role,
    and a BEFORE INSERT trigger refuses a row whose ``seq``, ``prev_hash`` or ``hash`` does not
    continue the chain (the database recomputes the sha256). Role ``desk_audit_writer`` has only
    SELECT and INSERT. Appends serialise on a transaction-scoped advisory lock.
``SqliteAuditLog``
    Same table and triggers in SQLite; appends serialise with ``BEGIN IMMEDIATE``. For tests and
    single-process tools.
``MemoryAuditLog``
    A list behind a lock, for other packages' unit tests.

Verification (``verify``) detects any edit, deletion, reordering or insertion inside the range and
names the first bad sequence number. Truncating the tail, or rewriting the whole chain consistently,
is invisible to a chain on its own; signed checkpoints catch both (``verify_checkpoint``).

Checkpoints sign ``f"{seq}:{root_hash}:{at}"`` (``at`` as serialised in the checkpoint's JSON) with
Ed25519. The private key comes from configuration (``CheckpointSigner.from_config``: a PEM file named
by ``DESK_AUDIT_SIGNING_KEY_FILE`` and the id in ``DESK_AUDIT_SIGNING_KEY_ID``); nothing is hardcoded.
Verifiers hold a map of key id to public key, so checkpoints signed before a key rotation keep
verifying with the retired key's public half. Each checkpoint is written write-once to the evidence
store (kind ``audit_checkpoint``) and an ``audit.checkpoint`` event is appended to the chain.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from desk.interfaces import AuditChainBroken, ChainVerification, EvidenceStore
from desk.types import Actor, Checkpoint, Event, EventType, Reason, ReasonCode, SubjectRef

GENESIS_HASH = "0" * 64
SHA256_RE = re.compile(r"[0-9a-f]{64}")
KEY_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
CHECKPOINT_KIND = "audit_checkpoint"
SERVICE_ACTOR = Actor(kind="service", id="desk.store.audit")

# ReasonCode has no audit-specific code yet; an additive proposal (audit_chain_broken) is in
# office/contracts/CHANGES.md. Until accepted, AuditChainBroken carries this code with
# params["check"] naming what failed.
_BROKEN_CODE = ReasonCode.insufficient_evidence


class AuditPayloadError(ValueError):
    """An event's ``data`` does not follow the agreed keys for its type (contracts README, 8)."""


class AuditConfigError(RuntimeError):
    """Signing or verification keys are missing or malformed in configuration."""


def _broken(check: str, message: str, **params: Any) -> AuditChainBroken:
    return AuditChainBroken(Reason(code=_BROKEN_CODE, message=message, params={"check": check, **params}))


# ---------------------------------------------------------------------------
# Hash rule
# ---------------------------------------------------------------------------


def canonical_event_json(event: Event) -> bytes:
    """Canonical JSON of an event, exactly as the contracts README defines it."""
    return json.dumps(
        event.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def entry_hash(prev_hash: str, canonical_event: bytes) -> str:
    """``sha256(prev_hash || canonical JSON of event)`` with prev_hash as ASCII hex."""
    if SHA256_RE.fullmatch(prev_hash) is None:
        raise ValueError("prev_hash must be 64 lowercase hex characters")
    return hashlib.sha256(prev_hash.encode("ascii") + canonical_event).hexdigest()


# ---------------------------------------------------------------------------
# Event payloads (contracts README, decision 8)
# ---------------------------------------------------------------------------

_STR = "str"
_STR_OR_INT = "str_or_int"
_STRS = "list_str"
_COUNT = "count"
_BOOL = "bool"
_PROGRESS = "progress"
_SEQ = "seq"
_SHA = "sha256"
_REASON = "reason_code"
_REASONS = "reason_codes"

_ACTIVITIES = frozenset({"run_started", "run_finished", "proposed", "asked", "idle", "stopped"})
_DESK_CHANGES = frozenset({"created", "roles", "folders", "thresholds", "settings", "team"})

EVENT_DATA_KEYS: dict[EventType, dict[str, Any]] = {
    EventType.feedback_created: {"feedback_id": _STR, "kind": _STR, "screen": _STR},
    EventType.system_updated: {
        "from_version": _STR,
        "to_version": _STR,
        "alembic_head": _STR,
        "rolled_back": _BOOL,
    },
    EventType.system_migrated: {
        "from_edition": _STR,
        "to_edition": _STR,
        "files": _COUNT,
        "versions": _COUNT,
    },
    EventType.change_set_created: {"task_type": _STR, "files": _STRS, "ops": _COUNT},
    EventType.change_set_state_changed: {
        "from_state": _STR,
        "to_state": _STR,
        "tier": _STR,
        "reasons": _REASONS,
    },
    EventType.decision_created: {"kind": _STR, "status": _STR, "tier": _STR, "escalation_level": _COUNT},
    EventType.decision_updated: {"kind": _STR, "status": _STR, "tier": _STR, "escalation_level": _COUNT},
    EventType.finding_opened: {"source": _STR, "severity": _STR, "status": _STR, "rule_id": _STR},
    EventType.finding_updated: {"source": _STR, "severity": _STR, "status": _STR, "rule_id": _STR},
    EventType.file_version_added: {
        "file_id": _STR,
        "version_id": _STR,
        "by_ai": _BOOL,
        "change_set_id": _STR,
    },
    EventType.human_change_recorded: {
        "file_id": _STR,
        "cells": _COUNT,
        "overwrote_ai": _BOOL,
        "structural": _BOOL,
    },
    EventType.onboarding_progress: {"file_id": _STR, "stage": _STR, "progress": _PROGRESS, "error": _STR},
    EventType.model_version_saved: {"file_id": _STR, "model_version_id": _STR, "classification": _STR},
    EventType.model_item_reviewed: {
        "model_version_id": _STR,
        "entity": _STR,
        "item_id": _STR,
        "status": _STR,
    },
    EventType.autonomy_changed: {
        "file_id": _STR,
        "task_type": _STR,
        "from_level": _STR_OR_INT,
        "to_level": _STR_OR_INT,
        "reason": _REASON,
    },
    EventType.employee_activity: {"employee_id": _STR, "activity": _ACTIVITIES, "run_id": _STR},
    EventType.extraction_completed: {"extraction_id": _STR, "status": _STR, "doc_type": _STR},
    EventType.work_item_changed: {"item_id": _STR, "kind": _STR, "status": _STR},
    EventType.desk_changed: {"change": _DESK_CHANGES},
    EventType.audit_checkpoint: {"seq": _SEQ, "root_hash": _SHA},
}

_REASON_CODES = frozenset(c.value for c in ReasonCode)
MAX_LABEL = 512  # payloads carry short labels, never document text


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _check_value(key: str, spec: Any, value: Any) -> None:
    if value is None:
        return  # not applicable (e.g. tier before tiering, error when there is none)
    ok: bool
    if isinstance(spec, frozenset):
        ok = value in spec
    elif spec == _STR:
        ok = isinstance(value, str) and len(value) <= MAX_LABEL
    elif spec == _STR_OR_INT:
        ok = (isinstance(value, str) and len(value) <= MAX_LABEL) or _is_int(value)
    elif spec == _STRS:
        ok = isinstance(value, list) and all(isinstance(x, str) and len(x) <= MAX_LABEL for x in value)
    elif spec == _COUNT:
        ok = _is_int(value) and value >= 0
    elif spec == _SEQ:
        ok = _is_int(value) and value >= 1
    elif spec == _BOOL:
        ok = isinstance(value, bool)
    elif spec == _PROGRESS:
        ok = _is_int(value) and 0 <= value <= 100
    elif spec == _SHA:
        ok = isinstance(value, str) and SHA256_RE.fullmatch(value) is not None
    elif spec == _REASON:
        ok = value in _REASON_CODES
    elif spec == _REASONS:
        ok = isinstance(value, list) and all(x in _REASON_CODES for x in value)
    else:  # pragma: no cover - table error
        raise AssertionError(spec)
    if not ok:
        raise AuditPayloadError(f"data.{key}={value!r} is not valid for this event type")


def validate_event_data(event: Event) -> None:
    """Refuse keys outside the agreed set for the event's type, and values of the wrong shape."""
    spec = EVENT_DATA_KEYS[event.type]
    unknown = set(event.data) - set(spec)
    if unknown:
        raise AuditPayloadError(f"{event.type.value} does not carry data keys {sorted(unknown)}")
    for key, value in event.data.items():
        _check_value(key, spec[key], value)


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------


def _check_key_id(key_id: str) -> str:
    if not isinstance(key_id, str) or KEY_ID_RE.fullmatch(key_id) is None:
        raise AuditConfigError("key id must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}")
    return key_id


def checkpoint_message(cp: Checkpoint) -> bytes:
    """The signed bytes: ``seq:root_hash:at`` with ``at`` as serialised in the checkpoint's JSON."""
    at = cp.model_dump(mode="json")["at"]
    return f"{cp.seq}:{cp.root_hash}:{at}".encode("ascii")


class CheckpointSigner:
    """Ed25519 signing key with its id. Construct from configuration, never from a literal."""

    def __init__(self, key_id: str, private_key: Any) -> None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        if not isinstance(private_key, Ed25519PrivateKey):
            raise AuditConfigError("the audit signing key must be an Ed25519 private key")
        self.key_id = _check_key_id(key_id)
        self._key = private_key

    @classmethod
    def from_pem(cls, key_id: str, pem: bytes, password: bytes | None = None) -> CheckpointSigner:
        from cryptography.hazmat.primitives.serialization import load_pem_private_key

        try:
            key = load_pem_private_key(pem, password=password)
        except (ValueError, TypeError) as exc:
            raise AuditConfigError("cannot load the audit signing key") from exc
        return cls(key_id, key)

    @classmethod
    def from_config(cls, env: Mapping[str, str] | None = None) -> CheckpointSigner:
        """``DESK_AUDIT_SIGNING_KEY_FILE`` (PKCS#8 PEM, from IT's vault), ``DESK_AUDIT_SIGNING_KEY_ID``
        and optionally ``DESK_AUDIT_SIGNING_KEY_PASSWORD_FILE``."""
        env = os.environ if env is None else env
        path = env.get("DESK_AUDIT_SIGNING_KEY_FILE")
        key_id = env.get("DESK_AUDIT_SIGNING_KEY_ID")
        if not path or not key_id:
            raise AuditConfigError("DESK_AUDIT_SIGNING_KEY_FILE and DESK_AUDIT_SIGNING_KEY_ID must be set")
        pw_file = env.get("DESK_AUDIT_SIGNING_KEY_PASSWORD_FILE")
        password = Path(pw_file).read_bytes().strip() if pw_file else None
        return cls.from_pem(key_id, Path(path).read_bytes(), password)

    def sign(self, message: bytes) -> str:
        return base64.b64encode(self._key.sign(message)).decode("ascii")

    def public_key_pem(self) -> bytes:
        from cryptography.hazmat.primitives import serialization

        return self._key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )


class CheckpointVerifier:
    """Public keys by key id. Keep retired keys here after a rotation so old checkpoints verify."""

    def __init__(self, public_keys: Mapping[str, Any]) -> None:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        self._keys: dict[str, Any] = {}
        for key_id, key in public_keys.items():
            if not isinstance(key, Ed25519PublicKey):
                raise AuditConfigError(f"public key {key_id} is not Ed25519")
            self._keys[_check_key_id(key_id)] = key

    @classmethod
    def from_pems(cls, pems: Mapping[str, bytes]) -> CheckpointVerifier:
        from cryptography.hazmat.primitives.serialization import load_pem_public_key

        return cls({kid: load_pem_public_key(pem) for kid, pem in pems.items()})

    @classmethod
    def from_config(cls, env: Mapping[str, str] | None = None) -> CheckpointVerifier:
        """``DESK_AUDIT_PUBLIC_KEYS_DIR``: one ``<key_id>.pem`` per key, current and retired."""
        env = os.environ if env is None else env
        directory = env.get("DESK_AUDIT_PUBLIC_KEYS_DIR")
        if not directory:
            raise AuditConfigError("DESK_AUDIT_PUBLIC_KEYS_DIR must be set")
        pems = {p.stem: p.read_bytes() for p in sorted(Path(directory).glob("*.pem"))}
        if not pems:
            raise AuditConfigError(f"no public keys in {directory}")
        return cls.from_pems(pems)

    @property
    def key_ids(self) -> frozenset[str]:
        return frozenset(self._keys)

    def verify(self, cp: Checkpoint) -> bool:
        from cryptography.exceptions import InvalidSignature

        key = self._keys.get(cp.key_id)
        if key is None:
            return False
        try:
            key.verify(base64.b64decode(cp.signature, validate=True), checkpoint_message(cp))
        except (InvalidSignature, ValueError):
            return False
        return True


def checkpoint_document(cp: Checkpoint) -> bytes:
    """Bytes written to the evidence store: canonical JSON without ``evidence_sha256``."""
    body = cp.model_dump(mode="json", exclude={"evidence_sha256"})
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def load_checkpoint(evidence: EvidenceStore, sha256: str) -> Checkpoint:
    """Read a checkpoint back from the evidence store (verified by the store on read)."""
    cp = Checkpoint.model_validate_json(evidence.get(sha256))
    return cp.model_copy(update={"evidence_sha256": sha256})


# ---------------------------------------------------------------------------
# Chain core
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StoredRow:
    seq: int
    prev_hash: str
    hash: str
    event_json: str


class _HashChainLog(ABC):
    """Shared append, verify and checkpoint logic. Back-ends supply storage and the append lock."""

    def __init__(
        self,
        *,
        signer: CheckpointSigner | None = None,
        evidence: EvidenceStore | None = None,
        validate_payloads: bool = True,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.signer = signer
        self.evidence = evidence
        self.validate_payloads = validate_payloads
        self._clock = clock or (lambda: dt.datetime.now(dt.UTC))

    # -- storage hooks ---------------------------------------------------------

    @abstractmethod
    def _append_locked(self, build: Callable[[int, str], StoredRow]) -> int:
        """Under the back-end's append lock: read the head, call ``build(next_seq, prev_hash)``,
        insert the row, commit, return its seq."""

    @abstractmethod
    def _rows(self, from_seq: int, to_seq: int | None) -> Iterator[StoredRow]:
        """Rows with from_seq <= seq <= to_seq in seq order."""

    @abstractmethod
    def head(self) -> tuple[int, str] | None:
        """(seq, hash) of the last row, or None for an empty chain."""

    # -- AuditLog ----------------------------------------------------------------

    def append(self, event: Event) -> int:
        if not isinstance(event, Event):
            raise TypeError("append takes a desk.types.Event")
        if self.validate_payloads:
            validate_event_data(event)
        canonical = canonical_event_json(event)
        text = canonical.decode("utf-8")

        def build(seq: int, prev_hash: str) -> StoredRow:
            return StoredRow(seq, prev_hash, entry_hash(prev_hash, canonical), text)

        return self._append_locked(build)

    def verify(self, from_seq: int = 1, to_seq: int | None = None) -> ChainVerification:
        if from_seq < 1 or (to_seq is not None and to_seq < from_seq):
            raise ValueError("need 1 <= from_seq <= to_seq")
        expected_prev = GENESIS_HASH
        if from_seq > 1:
            anchor = next(self._rows(from_seq - 1, from_seq - 1), None)
            if anchor is None:
                return ChainVerification(ok=False, checked=0, first_bad_seq=from_seq - 1)
            expected_prev = anchor.hash
        expected_seq = from_seq
        checked = 0
        for row in self._rows(from_seq, to_seq):
            if row.seq != expected_seq or not self._row_ok(row, expected_prev):
                return ChainVerification(ok=False, checked=checked, first_bad_seq=expected_seq)
            expected_prev = row.hash
            expected_seq += 1
            checked += 1
        if to_seq is not None and expected_seq <= to_seq:
            return ChainVerification(ok=False, checked=checked, first_bad_seq=expected_seq)
        return ChainVerification(ok=True, checked=checked)

    @staticmethod
    def _row_ok(row: StoredRow, expected_prev: str) -> bool:
        if row.prev_hash != expected_prev:
            return False
        try:
            event = Event.model_validate_json(row.event_json)
        except ValueError:
            return False
        canonical = canonical_event_json(event)
        if canonical != row.event_json.encode("utf-8"):
            return False
        return entry_hash(row.prev_hash, canonical) == row.hash

    def verify_or_raise(self, from_seq: int = 1, to_seq: int | None = None) -> ChainVerification:
        result = self.verify(from_seq, to_seq)
        if not result.ok:
            raise _broken(
                "chain", f"audit chain broken at seq {result.first_bad_seq}", seq=result.first_bad_seq
            )
        return result

    def checkpoint(self) -> Checkpoint:
        """Verify the chain, sign its head, store the checkpoint write-once, append an
        ``audit.checkpoint`` event. Returns the checkpoint with ``evidence_sha256`` set."""
        if self.signer is None or self.evidence is None:
            raise AuditConfigError("checkpoint needs a signer and an evidence store")
        head = self.head()
        if head is None:
            raise _broken("empty", "cannot checkpoint an empty chain")
        seq, root_hash = head
        self.verify_or_raise(1, seq)
        at = self._clock().astimezone(dt.UTC).replace(microsecond=0)
        unsigned = Checkpoint(seq=seq, root_hash=root_hash, at=at, key_id=self.signer.key_id, signature="")
        cp = unsigned.model_copy(update={"signature": self.signer.sign(checkpoint_message(unsigned))})
        sha = self.evidence.put(checkpoint_document(cp), CHECKPOINT_KIND)
        cp = cp.model_copy(update={"evidence_sha256": sha})
        self.append(
            Event(
                id=f"evt_{uuid.uuid4().hex}",
                seq=0,
                type=EventType.audit_checkpoint,
                at=at,
                desk_id=None,
                actor=SERVICE_ACTOR,
                subject=SubjectRef(kind="audit", id=sha),
                data={"seq": seq, "root_hash": root_hash},
            )
        )
        return cp

    def verify_checkpoint(self, cp: Checkpoint, verifier: CheckpointVerifier) -> ChainVerification:
        """Signature valid, the entry at ``cp.seq`` still has ``cp.root_hash``, and the chain up to it
        verifies. Catches tail truncation and a consistently rewritten chain."""
        if not verifier.verify(cp):
            raise _broken("signature", "checkpoint signature does not verify", key_id=cp.key_id)
        result = self.verify(1, cp.seq)
        if not result.ok:
            return result
        row = next(self._rows(cp.seq, cp.seq))
        if row.hash != cp.root_hash:
            # the chain is internally consistent but not the one that was signed: rewritten
            first = self._first_divergence(cp)
            return ChainVerification(ok=False, checked=result.checked, first_bad_seq=first)
        return result

    def _first_divergence(self, cp: Checkpoint) -> int:
        """Without the original rows only the checkpointed seq is known to differ; earlier
        checkpoint events on the chain narrow it down."""
        first = cp.seq
        for row in self._rows(1, cp.seq):
            event = Event.model_validate_json(row.event_json)
            if event.type == EventType.audit_checkpoint:
                earlier_seq = event.data.get("seq")
                earlier = next(self._rows(int(earlier_seq), int(earlier_seq)), None)  # type: ignore[arg-type]
                if earlier is None or earlier.hash != event.data.get("root_hash"):
                    return min(first, int(earlier_seq))  # type: ignore[arg-type]
        return first

    def entries(self, from_seq: int = 1, to_seq: int | None = None) -> Iterator[Any]:
        """``AuditEntry`` objects for export and the live stream."""
        from desk.types import AuditEntry

        for row in self._rows(from_seq, to_seq):
            yield AuditEntry(
                seq=row.seq,
                prev_hash=row.prev_hash,
                hash=row.hash,
                event=Event.model_validate_json(row.event_json),
            )


# ---------------------------------------------------------------------------
# In-memory back-end
# ---------------------------------------------------------------------------


class MemoryAuditLog(_HashChainLog):
    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self._lock = threading.Lock()
        self._data: list[StoredRow] = []

    def _append_locked(self, build: Callable[[int, str], StoredRow]) -> int:
        with self._lock:
            prev = self._data[-1].hash if self._data else GENESIS_HASH
            row = build(len(self._data) + 1, prev)
            self._data.append(row)
            return row.seq

    def _rows(self, from_seq: int, to_seq: int | None) -> Iterator[StoredRow]:
        with self._lock:
            snapshot = list(self._data)
        for row in sorted(snapshot, key=lambda r: r.seq):
            if row.seq >= from_seq and (to_seq is None or row.seq <= to_seq):
                yield row

    def head(self) -> tuple[int, str] | None:
        with self._lock:
            return (self._data[-1].seq, self._data[-1].hash) if self._data else None


# ---------------------------------------------------------------------------
# SQLite back-end
# ---------------------------------------------------------------------------

SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS audit_chain (
    seq         INTEGER PRIMARY KEY CHECK (seq >= 1),
    prev_hash   TEXT NOT NULL CHECK (length(prev_hash) = 64),
    hash        TEXT NOT NULL UNIQUE CHECK (length(hash) = 64),
    event_json  TEXT NOT NULL,
    appended_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TRIGGER IF NOT EXISTS audit_chain_no_update BEFORE UPDATE ON audit_chain
BEGIN SELECT RAISE(ABORT, 'audit_chain is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_chain_no_delete BEFORE DELETE ON audit_chain
BEGIN SELECT RAISE(ABORT, 'audit_chain is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_chain_link BEFORE INSERT ON audit_chain
WHEN NEW.seq <> coalesce((SELECT max(seq) FROM audit_chain), 0) + 1
  OR NEW.prev_hash <> coalesce((SELECT hash FROM audit_chain WHERE seq = NEW.seq - 1), '{genesis}')
BEGIN SELECT RAISE(ABORT, 'audit_chain row does not continue the chain'); END;
""".replace("{genesis}", GENESIS_HASH)


class SqliteAuditLog(_HashChainLog):
    def __init__(self, path: Path | str, **kw: Any) -> None:
        super().__init__(**kw)
        self.path = str(path)
        with self._connect() as conn:
            conn.executescript(SQLITE_DDL)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=60, isolation_level=None, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _append_locked(self, build: Callable[[int, str], StoredRow]) -> int:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute("SELECT seq, hash FROM audit_chain ORDER BY seq DESC LIMIT 1")
                last = cur.fetchone()
                row = build(last[0] + 1, last[1]) if last else build(1, GENESIS_HASH)
                conn.execute(
                    "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (?, ?, ?, ?)",
                    (row.seq, row.prev_hash, row.hash, row.event_json),
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            return row.seq
        finally:
            conn.close()

    def _rows(self, from_seq: int, to_seq: int | None) -> Iterator[StoredRow]:
        conn = self._connect()
        try:
            cur = conn.execute(
                "SELECT seq, prev_hash, hash, event_json FROM audit_chain "
                "WHERE seq >= ? AND (? IS NULL OR seq <= ?) ORDER BY seq",
                (from_seq, to_seq, to_seq),
            )
            while batch := cur.fetchmany(1000):
                for r in batch:
                    yield StoredRow(*r)
        finally:
            conn.close()

    def head(self) -> tuple[int, str] | None:
        conn = self._connect()
        try:
            r = conn.execute("SELECT seq, hash FROM audit_chain ORDER BY seq DESC LIMIT 1").fetchone()
            return (r[0], r[1]) if r else None
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# PostgreSQL back-end
# ---------------------------------------------------------------------------

POSTGRES_DDL = """-- S3 audit chain (generated from desk/store/audit.py POSTGRES_DDL; keep in sync)
CREATE TABLE IF NOT EXISTS audit_chain (
    seq         bigint PRIMARY KEY CHECK (seq >= 1),
    prev_hash   char(64) NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    hash        char(64) NOT NULL UNIQUE CHECK (hash ~ '^[0-9a-f]{64}$'),
    event_json  text NOT NULL,
    appended_at timestamptz NOT NULL DEFAULT now()
);

-- Both functions pin search_path (pg_temp last, explicitly) and read the table through the trigger's own
-- schema, so a temporary or same-named table can never stand in for audit_chain inside the check.
CREATE OR REPLACE FUNCTION audit_chain_reject_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'audit_chain is append-only: % refused', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE OR REPLACE FUNCTION audit_chain_check_link() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    last_seq  bigint;
    last_hash char(64);
BEGIN
    EXECUTE format('SELECT seq, hash FROM %I.%I ORDER BY seq DESC LIMIT 1', TG_TABLE_SCHEMA, TG_TABLE_NAME)
        INTO last_seq, last_hash;
    IF NEW.seq <> coalesce(last_seq, 0) + 1
       OR NEW.prev_hash <> coalesce(last_hash, repeat('0', 64))
       OR NEW.hash <> encode(sha256(convert_to(NEW.prev_hash || NEW.event_json, 'UTF8')), 'hex') THEN
        RAISE EXCEPTION 'audit_chain row % does not continue the chain', NEW.seq
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER audit_chain_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_chain
    FOR EACH ROW EXECUTE FUNCTION audit_chain_reject_change();
CREATE OR REPLACE TRIGGER audit_chain_no_truncate
    BEFORE TRUNCATE ON audit_chain
    FOR EACH STATEMENT EXECUTE FUNCTION audit_chain_reject_change();
CREATE OR REPLACE TRIGGER audit_chain_link
    BEFORE INSERT ON audit_chain
    FOR EACH ROW EXECUTE FUNCTION audit_chain_check_link();

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'desk_audit_writer') THEN
        CREATE ROLE desk_audit_writer NOLOGIN;
    END IF;
END $$;
REVOKE ALL ON audit_chain FROM PUBLIC;
REVOKE ALL ON audit_chain FROM desk_audit_writer;
GRANT SELECT, INSERT ON audit_chain TO desk_audit_writer;
"""

# Advisory lock key for appends: the first 8 bytes of sha256("desk.audit_chain") as a signed bigint.
ADVISORY_LOCK_KEY = int.from_bytes(hashlib.sha256(b"desk.audit_chain").digest()[:8], "big", signed=True)


class PostgresAuditLog(_HashChainLog):
    """``connect`` returns a new psycopg 3 connection (e.g. from a pool); one is used per operation,
    so one instance is safe to share between threads."""

    def __init__(self, connect: Callable[[], Any] | str, *, install: bool = False, **kw: Any) -> None:
        super().__init__(**kw)
        if isinstance(connect, str):
            import psycopg

            conninfo = connect
            self._connect: Callable[[], Any] = lambda: psycopg.connect(conninfo)
        else:
            self._connect = connect
        if install:
            self.install()

    def install(self) -> None:
        """Apply ``POSTGRES_DDL`` (needs a role allowed to create roles; normally a migration)."""
        with self._connect() as conn:
            conn.execute(POSTGRES_DDL)

    def _append_locked(self, build: Callable[[int, str], StoredRow]) -> int:
        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK_KEY,))
            last = conn.execute("SELECT seq, hash FROM audit_chain ORDER BY seq DESC LIMIT 1").fetchone()
            row = build(last[0] + 1, last[1]) if last else build(1, GENESIS_HASH)
            conn.execute(
                "INSERT INTO audit_chain (seq, prev_hash, hash, event_json) VALUES (%s, %s, %s, %s)",
                (row.seq, row.prev_hash, row.hash, row.event_json),
            )
            return row.seq

    def _rows(self, from_seq: int, to_seq: int | None) -> Iterator[StoredRow]:
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT seq, prev_hash, hash, event_json FROM audit_chain "
                "WHERE seq >= %s AND (%s::bigint IS NULL OR seq <= %s::bigint) ORDER BY seq",
                (from_seq, to_seq, to_seq),
            )
            while batch := cur.fetchmany(1000):
                for r in batch:
                    yield StoredRow(r[0], r[1], r[2], r[3])

    def head(self) -> tuple[int, str] | None:
        with self._connect() as conn:
            r = conn.execute("SELECT seq, hash FROM audit_chain ORDER BY seq DESC LIMIT 1").fetchone()
            return (r[0], r[1]) if r else None

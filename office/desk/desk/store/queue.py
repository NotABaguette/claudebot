"""S1 work queue on PostgreSQL (``interfaces.Queue``).

Jobs are rows of ``jobs`` (``desk.store.models.JobRow``). Every time comparison uses the database clock,
so workers on different hosts agree.

``enqueue``
    Insert a job; with a ``dedupe_key`` a second enqueue while the first is still queued, running or
    parked (same desk) returns ``None`` (a unique partial index decides, so concurrent enqueues cannot both
    win). A finished job does not block a new one.
``claim``
    ``SELECT ... FOR UPDATE SKIP LOCKED`` on the best claimable job: lowest ``priority`` (0-9) first, then
    oldest ``run_after``. Claimable: queued or parked jobs whose ``run_after`` has passed, and running jobs
    whose lease expired (their worker died; the job is reclaimed and counts an attempt). A job whose lease
    expired on its last attempt goes ``dead`` instead. Two workers never get the same job.
``heartbeat``
    Extend the lease while the job is still held by that worker.
``complete`` / ``fail`` / ``park``
    Only while the job is ``running`` (and, given ``worker=``, held by that worker: pass it, so a worker
    whose lease expired and whose job was reclaimed cannot finish it a second time; ``LeaseLost``).
    ``fail`` retries after ``retry_in_s`` or, when ``None``, after an exponential backoff
    (``backoff_base_s * 2**(attempts-1)``, capped at ``backoff_cap_s``); after ``max_attempts`` attempts
    the job is ``dead``; ``permanent=True`` fails it at once (``failed``).
    ``park`` waits until a time, until an event (``signal``), or until whichever comes first; parking does
    not use up an attempt.

States: ``queued``, ``running``, ``parked``, ``done``, ``failed`` (given up by the worker), ``dead``
(attempts exhausted).

Waiting decisions are not jobs: they are ``decisions`` rows with ``status = 'open'`` and ``escalate_at``;
``due_escalations`` lists the ones due (across desks, ids only) for the escalation job to enqueue.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from desk.interfaces import Job

_KIND_RE = re.compile(r"^[a-z][a-z0-9_.]{0,63}$")
_DESK_RE = re.compile(r"^dsk_[0-9A-Za-z][0-9A-Za-z_-]{0,63}$")
_WORKER_RE = re.compile(r"^[\x21-\x7e]{1,200}$")
_ACTIVE = "('queued', 'running', 'parked')"
_DEFAULT_MAX_ATTEMPTS = 5  # server default of jobs.max_attempts (models.JobRow)


class QueueError(ValueError):
    """An argument the queue refuses."""


class LeaseLost(RuntimeError):
    """The job is no longer running under this worker (finished, or reclaimed after its lease expired)."""


@dataclass(frozen=True, slots=True)
class JobState:
    """A job as stored, for inspection and tests."""

    id: int
    kind: str
    desk_id: str | None
    payload: Mapping[str, Any]
    priority: int
    state: str
    attempts: int
    max_attempts: int
    run_after: dt.datetime
    lease_until: dt.datetime | None
    claimed_by: str | None
    parked_event: str | None
    last_error: str | None


def _kind(kind: str) -> str:
    if not isinstance(kind, str) or not _KIND_RE.fullmatch(kind):
        raise QueueError(f"job kind must match {_KIND_RE.pattern}: {kind!r}")
    return kind


def _desk(desk: str | None) -> str | None:
    if desk is not None and (not isinstance(desk, str) or not _DESK_RE.fullmatch(desk)):
        raise QueueError(f"invalid desk id: {desk!r}")
    return desk


def _worker(worker: str) -> str:
    if not isinstance(worker, str) or not _WORKER_RE.fullmatch(worker):
        raise QueueError(f"worker name must be 1-200 printable ASCII characters without spaces: {worker!r}")
    return worker


def _seconds(value: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
        raise QueueError(f"{what} must be a finite number of seconds >= 0: {value!r}")
    return float(value)


def _aware(value: dt.datetime, what: str) -> dt.datetime:
    if not isinstance(value, dt.datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise QueueError(f"{what} must be a timezone-aware datetime: {value!r}")
    return value


class PgQueue:
    """``interfaces.Queue`` on PostgreSQL. Thread-safe: every call uses its own pooled connection and
    transaction. Connect as ``desk_worker`` (sees every job) or ``desk_app`` (enqueue and read for the
    acting user's desks only; pass a ``conn`` already set up with ``models.set_actor``). The app role may
    enqueue only the kinds of ``desk_person_job_kinds()``, at priority 5 or later, with ``run_after`` at
    most one day ahead, a dedupe key ``<kind>:<acting user>:...`` and the default ``max_attempts``
    (migration ``0004_authz``)."""

    def __init__(
        self,
        engine: Engine,
        *,
        default_max_attempts: int = 5,
        backoff_base_s: float = 10.0,
        backoff_cap_s: float = 3600.0,
    ) -> None:
        if default_max_attempts < 1:
            raise QueueError("default_max_attempts must be >= 1")
        self.engine = engine
        self.default_max_attempts = default_max_attempts
        self.backoff_base_s = _seconds(backoff_base_s, "backoff_base_s")
        self.backoff_cap_s = _seconds(backoff_cap_s, "backoff_cap_s")

    # -- helpers ---------------------------------------------------------------------------------------

    def _tx(self, conn: Connection | None) -> Any:
        """Use the caller's connection (and its transaction and identity) or a fresh transaction."""
        if conn is not None:
            return nullcontext(conn)
        return self.engine.begin()

    def backoff(self, attempts: int) -> float:
        """Delay before the next try after ``attempts`` attempts."""
        return min(self.backoff_cap_s, self.backoff_base_s * (2 ** max(attempts - 1, 0)))

    # -- interface -------------------------------------------------------------------------------------

    def enqueue(
        self,
        kind: str,
        payload: Mapping[str, Any],
        desk: str | None,
        priority: int = 5,
        dedupe_key: str | None = None,
        *,
        run_after: dt.datetime | None = None,
        max_attempts: int | None = None,
        conn: Connection | None = None,
    ) -> int | None:
        """Returns the job id, or ``None`` when ``dedupe_key`` is already queued, running or parked for the
        same desk."""
        _kind(kind)
        _desk(desk)
        if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 9:
            raise QueueError(f"priority must be an integer 0 (first) to 9: {priority!r}")
        if dedupe_key is not None and (not isinstance(dedupe_key, str) or not 1 <= len(dedupe_key) <= 512):
            raise QueueError("dedupe_key must be a string of 1-512 characters")
        if run_after is not None:
            _aware(run_after, "run_after")
        attempts = self.default_max_attempts if max_attempts is None else max_attempts
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
            raise QueueError("max_attempts must be an integer >= 1")
        try:
            body = json.dumps(dict(payload), ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as e:
            raise QueueError(f"payload must be JSON-serialisable without NaN or infinity: {e}") from e
        # max_attempts is sent only when it differs from the column default: the app role may not set it
        # (migration 0004_authz grants it desk_id, kind, payload, priority, dedupe_key and run_after only).
        extra_col, extra_val = (
            ("", "") if attempts == _DEFAULT_MAX_ATTEMPTS else (", max_attempts", ", :max_attempts")
        )
        with self._tx(conn) as c:
            row = c.execute(
                text(
                    "INSERT INTO jobs "
                    f"  (desk_id, kind, payload, priority, dedupe_key, run_after{extra_col}) "
                    "VALUES (:desk, :kind, CAST(:payload AS jsonb), :priority, :dedupe, "
                    f"        coalesce(CAST(:run_after AS timestamptz), now()){extra_val}) "
                    "ON CONFLICT (coalesce(desk_id, ''), dedupe_key) "
                    f"  WHERE dedupe_key IS NOT NULL AND state IN {_ACTIVE} DO NOTHING "
                    "RETURNING id"
                ),
                {
                    "desk": desk,
                    "kind": kind,
                    "payload": body,
                    "priority": priority,
                    "dedupe": dedupe_key,
                    "max_attempts": attempts,
                    "run_after": run_after,
                },
            ).first()
        return None if row is None else int(row[0])

    def claim(self, kinds: Sequence[str], worker: str, lease_s: float = 300.0) -> Job | None:
        if isinstance(kinds, str):
            raise QueueError("kinds is a sequence of kinds, not one string")
        ks = [_kind(k) for k in kinds]
        if not ks:
            raise QueueError("kinds must not be empty")
        _worker(worker)
        lease = _seconds(lease_s, "lease_s")
        if lease <= 0:
            raise QueueError("lease_s must be > 0")
        with self.engine.begin() as c:
            # A job whose lease expired on its last attempt is dead, not retried forever.
            c.execute(
                text(
                    "UPDATE jobs SET state = 'dead', finished_at = now(), updated_at = now(), "
                    "  last_error = 'lease expired on the last attempt (worker ' || claimed_by || ')' "
                    "WHERE id IN (SELECT id FROM jobs WHERE state = 'running' AND lease_until < now() "
                    "  AND attempts >= max_attempts AND kind = ANY(:kinds) FOR UPDATE SKIP LOCKED)"
                ),
                {"kinds": ks},
            )
            row = c.execute(
                text(
                    "WITH c AS ("
                    "  SELECT id FROM jobs"
                    "  WHERE kind = ANY(:kinds) AND ("
                    "        (state IN ('queued', 'parked') AND run_after <= now())"
                    "     OR (state = 'running' AND lease_until < now() AND attempts < max_attempts))"
                    "  ORDER BY priority, run_after, id"
                    "  LIMIT 1 FOR UPDATE SKIP LOCKED) "
                    "UPDATE jobs j SET state = 'running', claimed_by = :worker, attempts = j.attempts + 1, "
                    "  lease_until = now() + make_interval(secs => :lease), heartbeat_at = now(), "
                    "  parked_event = NULL, updated_at = now() "
                    "FROM c WHERE j.id = c.id "
                    "RETURNING j.id, j.kind, j.desk_id, j.payload, j.priority, j.attempts, j.lease_until"
                ),
                {"kinds": ks, "worker": worker, "lease": lease},
            ).first()
        if row is None:
            return None
        return Job(
            id=int(row.id),
            kind=row.kind,
            desk_id=row.desk_id,
            payload=row.payload,
            priority=int(row.priority),
            attempts=int(row.attempts),
            lease_until=row.lease_until,
        )

    def heartbeat(self, job_id: int, worker: str, lease_s: float = 300.0) -> bool:
        """Extend the lease; ``False`` when the job is no longer held by ``worker``."""
        _worker(worker)
        lease = _seconds(lease_s, "lease_s")
        with self.engine.begin() as c:
            row = c.execute(
                text(
                    "UPDATE jobs SET lease_until = now() + make_interval(secs => :lease), "
                    "  heartbeat_at = now(), updated_at = now() "
                    "WHERE id = :id AND state = 'running' AND claimed_by = :worker "
                    "RETURNING id"
                ),
                {"id": job_id, "worker": worker, "lease": lease},
            ).first()
        return row is not None

    def complete(self, job_id: int, *, worker: str | None = None) -> None:
        with self.engine.begin() as c:
            self._held(c, job_id, worker)
            c.execute(
                text(
                    "UPDATE jobs SET state = 'done', finished_at = now(), updated_at = now(), "
                    "  lease_until = NULL, last_error = NULL WHERE id = :id"
                ),
                {"id": job_id},
            )

    def fail(
        self,
        job_id: int,
        error: str,
        retry_in_s: float | None = None,
        *,
        worker: str | None = None,
        permanent: bool = False,
    ) -> None:
        delay = None if retry_in_s is None else _seconds(retry_in_s, "retry_in_s")
        with self.engine.begin() as c:
            attempts, max_attempts = self._held(c, job_id, worker)
            if permanent or attempts >= max_attempts:
                c.execute(
                    text(
                        "UPDATE jobs SET state = :state, last_error = :error, finished_at = now(), "
                        "  updated_at = now(), lease_until = NULL WHERE id = :id"
                    ),
                    {"id": job_id, "state": "failed" if permanent else "dead", "error": error[:8000]},
                )
                return
            wait = self.backoff(attempts) if delay is None else delay
            c.execute(
                text(
                    "UPDATE jobs SET state = 'queued', last_error = :error, lease_until = NULL, "
                    "  run_after = now() + make_interval(secs => :wait), updated_at = now() WHERE id = :id"
                ),
                {"id": job_id, "error": error[:8000], "wait": wait},
            )

    def park(
        self,
        job_id: int,
        until: dt.datetime | None = None,
        event: str | None = None,
        *,
        worker: str | None = None,
    ) -> None:
        if until is None and event is None:
            raise QueueError("park needs until, event, or both")
        if until is not None:
            _aware(until, "until")
        if event is not None and (not isinstance(event, str) or not 1 <= len(event) <= 512):
            raise QueueError("event must be a string of 1-512 characters")
        with self.engine.begin() as c:
            self._held(c, job_id, worker)
            c.execute(
                text(
                    "UPDATE jobs SET state = 'parked', parked_event = :event, "
                    "  run_after = coalesce(CAST(:until AS timestamptz), 'infinity'), lease_until = NULL, "
                    "  attempts = greatest(attempts - 1, 0), updated_at = now() WHERE id = :id"
                ),
                {"id": job_id, "event": event, "until": until},
            )

    # -- extras ----------------------------------------------------------------------------------------

    def signal(self, event: str, desk: str | None, *, conn: Connection | None = None) -> int:
        """Resume the jobs of ``desk`` (``None``: desk-less jobs) parked on ``event``; returns how many."""
        _desk(desk)
        with self._tx(conn) as c:
            res = c.execute(
                text(
                    "UPDATE jobs SET state = 'queued', parked_event = NULL, run_after = now(), "
                    "  updated_at = now() "
                    "WHERE state = 'parked' AND parked_event = :event AND desk_id IS NOT DISTINCT FROM :desk"
                ),
                {"event": event, "desk": desk},
            )
        return int(res.rowcount or 0)

    def get(self, job_id: int, *, conn: Connection | None = None) -> JobState | None:
        with self._tx(conn) as c:
            r = c.execute(
                text(
                    "SELECT id, kind, desk_id, payload, priority, state, attempts, max_attempts, run_after, "
                    "lease_until, claimed_by, parked_event, last_error FROM jobs WHERE id = :id"
                ),
                {"id": job_id},
            ).first()
        return None if r is None else JobState(*r)

    def _held(self, c: Connection, job_id: int, worker: str | None) -> tuple[int, int]:
        """Lock the job row and check it is running (under ``worker`` when given)."""
        r = c.execute(
            text("SELECT state, claimed_by, attempts, max_attempts FROM jobs WHERE id = :id FOR UPDATE"),
            {"id": job_id},
        ).first()
        if r is None:
            raise LeaseLost(f"job {job_id} does not exist")
        if r.state != "running" or (worker is not None and r.claimed_by != worker):
            raise LeaseLost(f"job {job_id} is {r.state} under {r.claimed_by!r}, not running under {worker!r}")
        return int(r.attempts), int(r.max_attempts)


def due_escalations(conn: Connection, limit: int = 100) -> list[tuple[str, str]]:
    """``(desk_id, decision_id)`` of open decisions whose ``escalate_at`` has passed, across desks, oldest
    first. Ids only (``desk_due_escalations()``, a SECURITY DEFINER function), so a worker can enqueue one
    desk-scoped escalation job per decision without reading any desk's data."""
    rows = conn.execute(text("SELECT desk_id, decision_id FROM desk_due_escalations(:n)"), {"n": limit})
    return [(r[0], r[1]) for r in rows]

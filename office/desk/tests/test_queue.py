# ruff: noqa: E501  (SQL text)
"""S1 work queue against PostgreSQL, through the worker login role (row security on).

Covers enqueue/claim/complete, priorities, dedupe (also under concurrent enqueues), retry with explicit
and exponential backoff, dead and failed jobs, parking until a time or an event, leases and heartbeats, a
worker process killed with SIGKILL whose job is reclaimed, and many concurrent workers with no double
claim."""

from __future__ import annotations

import datetime as dt
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import S1Db
from db_seed import insert_desk

pytest.importorskip("sqlalchemy")
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from desk.interfaces import Job, Queue
from desk.store import models as M
from desk.store.queue import LeaseLost, PgQueue, QueueError, due_escalations

DESK_DIR = Path(__file__).resolve().parents[1]


def kind() -> str:
    return f"k{uuid.uuid4().hex[:12]}"


@pytest.fixture(scope="module")
def desks(engines) -> tuple[str, str]:
    with engines["owner"].begin() as c:
        return insert_desk(c, "qa"), insert_desk(c, "qb")


@pytest.fixture
def q(engines) -> PgQueue:
    return PgQueue(engines["worker"], backoff_base_s=0.2, backoff_cap_s=1.0)


def wait_until(pred, timeout: float = 5.0, step: float = 0.05):  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = pred()
        if got:
            return got
        time.sleep(step)
    return pred()


def test_implements_the_interface(q: PgQueue) -> None:
    assert isinstance(q, Queue)


def test_enqueue_claim_complete(q: PgQueue, desks) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {"file_id": "fil_1", "نام": "خرید"}, a, priority=3)
    assert isinstance(jid, int)
    job = q.claim([k], "w1", lease_s=30)
    assert isinstance(job, Job)
    assert (job.id, job.kind, job.desk_id, job.priority, job.attempts) == (jid, k, a, 3, 1)
    assert job.payload == {"file_id": "fil_1", "نام": "خرید"}
    assert job.lease_until.tzinfo is not None
    assert q.claim([k], "w2") is None
    q.complete(jid, worker="w1")
    assert q.get(jid).state == "done"
    assert q.claim([k], "w2") is None
    with pytest.raises(LeaseLost):
        q.complete(jid)


def test_priority_then_age(q: PgQueue, desks) -> None:
    a, b = desks
    k = kind()
    low = q.enqueue(k, {}, a, priority=9)
    first = q.enqueue(k, {}, b, priority=0)
    mid1 = q.enqueue(k, {}, a, priority=5)
    mid2 = q.enqueue(k, {}, None, priority=5)
    got = [q.claim([k], "w").id for _ in range(4)]
    assert got == [first, mid1, mid2, low]


def test_claim_filters_by_kind(q: PgQueue, desks) -> None:
    a, _ = desks
    k1, k2 = kind(), kind()
    j2 = q.enqueue(k2, {}, a)
    assert q.claim([k1], "w") is None
    assert q.claim([k1, k2], "w").id == j2


def test_dedupe(q: PgQueue, desks) -> None:
    a, b = desks
    k = kind()
    key = f"fv_{uuid.uuid4().hex[:8]}"
    first = q.enqueue(k, {}, a, dedupe_key=key)
    assert first is not None
    assert q.enqueue(k, {"again": True}, a, dedupe_key=key) is None
    assert q.enqueue(k, {}, b, dedupe_key=key) is not None  # another desk
    job = q.claim([k], "w")
    assert job.id == first  # same priority: the older job first
    assert q.enqueue(k, {}, a, dedupe_key=key) is None  # still running
    q.complete(job.id)
    assert q.enqueue(k, {}, a, dedupe_key=key) is not None  # finished jobs do not block


def test_dedupe_under_concurrent_enqueue(q: PgQueue, desks) -> None:
    a, _ = desks
    k = kind()
    key = f"dup-{uuid.uuid4().hex}"
    barrier = threading.Barrier(12)

    def go(_: int) -> int | None:
        barrier.wait()
        return q.enqueue(k, {}, a, dedupe_key=key)

    with ThreadPoolExecutor(12) as ex:
        ids = list(ex.map(go, range(12)))
    assert sum(i is not None for i in ids) == 1


def test_fail_with_explicit_retry(q: PgQueue, desks) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a)
    job = q.claim([k], "w")
    q.fail(job.id, "نتوانستم فایل را بخوانم", retry_in_s=0.4, worker="w")
    st = q.get(jid)
    assert (st.state, st.last_error) == ("queued", "نتوانستم فایل را بخوانم")
    assert q.claim([k], "w") is None  # not before its time
    again = wait_until(lambda: q.claim([k], "w"), timeout=3)
    assert again.id == jid and again.attempts == 2


def test_exponential_backoff_then_dead(q: PgQueue, desks, engines) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a, max_attempts=3)
    assert [q.backoff(n) for n in (1, 2, 3, 4)] == [0.2, 0.4, 0.8, 1.0]
    for attempt in (1, 2):
        job = wait_until(lambda: q.claim([k], "w"), timeout=4)
        assert job.attempts == attempt
        q.fail(job.id, f"boom {attempt}")
        with engines["owner"].connect() as c:
            delay = c.execute(
                text("SELECT extract(epoch FROM run_after - updated_at) FROM jobs WHERE id = :i"), {"i": jid}
            ).scalar()
        assert float(delay) == pytest.approx(q.backoff(attempt), abs=0.05)
    job = wait_until(lambda: q.claim([k], "w"), timeout=4)
    assert job.attempts == 3
    q.fail(job.id, "boom 3", retry_in_s=0)
    assert q.get(jid).state == "dead"
    assert q.claim([k], "w") is None


def test_permanent_failure(q: PgQueue, desks) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a)
    q.claim([k], "w")
    q.fail(jid, "bad input", permanent=True)
    assert q.get(jid).state == "failed"
    assert q.claim([k], "w") is None


def test_park_until_time_resumes(q: PgQueue, desks, engines) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a)
    job = q.claim([k], "w")
    with engines["owner"].connect() as c:
        now = c.execute(text("SELECT now()")).scalar()
    q.park(job.id, until=now + dt.timedelta(seconds=0.5), worker="w")
    assert q.get(jid).state == "parked"
    assert q.claim([k], "w") is None
    resumed = wait_until(lambda: q.claim([k], "w"), timeout=3)
    assert resumed.id == jid
    assert resumed.attempts == 1  # parking does not use up an attempt


def test_park_until_event_resumes_on_signal_for_that_desk_only(q: PgQueue, desks) -> None:
    a, b = desks
    k = kind()
    ja = q.enqueue(k, {}, a)
    jb = q.enqueue(k, {}, b)
    ev = f"decision.decided:dec_{uuid.uuid4().hex[:8]}"
    for _ in range(2):
        job = q.claim([k], "w")
        q.park(job.id, event=ev)
    assert q.claim([k], "w") is None
    assert q.signal(ev, a) == 1
    assert q.claim([k], "w").id == ja
    assert q.claim([k], "w") is None
    assert q.signal("other", b) == 0
    assert q.signal(ev, b) == 1
    assert q.claim([k], "w").id == jb


def test_park_until_time_or_event_whichever_first(q: PgQueue, desks, engines) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a)
    q.claim([k], "w")
    with engines["owner"].connect() as c:
        now = c.execute(text("SELECT now()")).scalar()
    q.park(jid, until=now + dt.timedelta(seconds=0.4), event="never-comes")
    assert wait_until(lambda: q.claim([k], "w"), timeout=3).id == jid


def test_lease_expiry_reclaims_and_fences_the_old_worker(q: PgQueue, desks) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a)
    q.claim([k], "w-old", lease_s=0.4)
    assert q.claim([k], "w-new") is None  # lease still held
    job = wait_until(lambda: q.claim([k], "w-new", lease_s=30), timeout=3)
    assert job.id == jid and job.attempts == 2
    assert q.heartbeat(jid, "w-old") is False
    with pytest.raises(LeaseLost):
        q.complete(jid, worker="w-old")
    with pytest.raises(LeaseLost):
        q.fail(jid, "late", worker="w-old")
    q.complete(jid, worker="w-new")


def test_heartbeat_keeps_the_lease(q: PgQueue, desks) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a)
    q.claim([k], "w1", lease_s=0.5)
    for _ in range(4):
        time.sleep(0.25)
        assert q.heartbeat(jid, "w1", lease_s=0.5)
        assert q.claim([k], "w2") is None
    q.complete(jid, worker="w1")


def test_lease_expiry_on_last_attempt_is_dead(q: PgQueue, desks) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {}, a, max_attempts=1)
    q.claim([k], "w", lease_s=0.3)
    time.sleep(0.5)
    assert q.claim([k], "w2") is None
    st = q.get(jid)
    assert st.state == "dead" and "lease expired" in st.last_error


WORKER_SCRIPT = """
import os, signal, sys
from sqlalchemy import create_engine
from desk.store.queue import PgQueue
q = PgQueue(create_engine(sys.argv[1]))
job = q.claim([sys.argv[2]], "doomed-" + str(os.getpid()), lease_s=float(sys.argv[3]))
print(job.id if job else "none", flush=True)
os.kill(os.getpid(), signal.SIGKILL)  # die holding the job: no complete, no fail, no clean disconnect
"""


def test_killed_worker_job_is_reclaimed(q: PgQueue, desks, s1_db: S1Db) -> None:
    a, _ = desks
    k = kind()
    jid = q.enqueue(k, {"step": "onboard"}, a)
    proc = subprocess.run(
        [sys.executable, "-c", WORKER_SCRIPT, s1_db.url("s1_worker"), k, "1.0"],
        capture_output=True,
        text=True,
        cwd=DESK_DIR,
        env={**os.environ, "PYTHONPATH": str(DESK_DIR)},
        timeout=60,
    )
    assert proc.returncode == -signal.SIGKILL, proc.stderr
    assert proc.stdout.strip() == str(jid)
    st = q.get(jid)
    assert st.state == "running" and st.claimed_by.startswith("doomed-")
    assert q.claim([k], "survivor") is None  # lease not yet expired
    job = wait_until(lambda: q.claim([k], "survivor", lease_s=30), timeout=5)
    assert job.id == jid and job.attempts == 2 and job.payload == {"step": "onboard"}
    q.complete(jid, worker="survivor")
    assert q.get(jid).state == "done"


def test_many_workers_never_double_claim(q: PgQueue, desks) -> None:
    a, b = desks
    k = kind()
    n_jobs, n_workers = 600, 16
    ids = {q.enqueue(k, {"i": i}, a if i % 2 else b, priority=i % 10) for i in range(n_jobs)}
    assert len(ids) == n_jobs
    claims: list[tuple[str, int]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(n_workers)

    def worker(w: int) -> None:
        name = f"w{w}"
        barrier.wait()
        while True:
            job = q.claim([k], name, lease_s=60)
            if job is None:
                return
            with lock:
                claims.append((name, job.id))
            q.complete(job.id, worker=name)

    threads = [threading.Thread(target=worker, args=(w,)) for w in range(n_workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    per_job = Counter(j for _, j in claims)
    assert set(per_job) == ids
    assert max(per_job.values()) == 1, "a job was claimed twice"
    assert len({w for w, _ in claims}) > 1  # the work really was spread
    with q.engine.connect() as c:
        states = c.execute(
            text("SELECT state, count(*) FROM jobs WHERE kind = :k GROUP BY state"), {"k": k}
        ).all()
    assert dict(states) == {"done": n_jobs}


def test_app_role_enqueues_only_for_its_desks(engines, desks) -> None:
    a, b = desks
    with engines["owner"].begin() as c:
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES (:d, 'user', 'u-qa', 'member')"
            ),
            {"d": a},
        )
    q_app = PgQueue(engines["app"])
    k = "workbook.onboard"  # one of desk_person_job_kinds() (0004_authz)
    with M.acting_as(engines["app"], "u-qa") as c:
        jid = q_app.enqueue(k, {}, a, conn=c)
        assert q_app.get(jid, conn=c).desk_id == a
    with (
        M.acting_as(engines["app"], "u-qa") as c,
        pytest.raises(ProgrammingError, match="row-level security"),
    ):
        q_app.enqueue(k, {}, b, conn=c)
    with (
        M.acting_as(engines["app"], "u-qa") as c,
        pytest.raises(ProgrammingError, match="row-level security"),
    ):
        q_app.enqueue(k, {}, None, conn=c)
    with M.acting_as(engines["app"], "u-qa") as c, pytest.raises(ProgrammingError, match="permission denied"):
        c.execute(text("UPDATE jobs SET state = 'done' WHERE desk_id = :d"), {"d": a})


def test_due_escalations_lists_ids_across_desks(engines, desks) -> None:
    a, b = desks
    with engines["owner"].begin() as c:
        for desk, due in ((a, "now() - interval '1 minute'"), (b, "now() + interval '1 hour'")):
            c.execute(
                text(
                    "INSERT INTO decisions (id, desk_id, kind, title, question, escalate_at) "
                    f"VALUES (:id, :d, 'question', '{{}}', 'کدام تامین‌کننده؟', {due})"
                ),
                {"id": f"dec_esc{uuid.uuid4().hex[:8]}", "d": desk},
            )
    with engines["worker"].begin() as c:
        due = due_escalations(c)
    assert a in {d for d, _ in due}
    assert b not in {d for d, _ in due}
    with M.acting_as(engines["app"], "u-qa") as c, pytest.raises(ProgrammingError, match="permission denied"):
        due_escalations(c)


@pytest.mark.parametrize(
    "call",
    [
        lambda q: q.enqueue("Bad Kind", {}, None),
        lambda q: q.enqueue("ok", {}, "cs_1"),
        lambda q: q.enqueue("ok", {}, None, priority=10),
        lambda q: q.enqueue("ok", {}, None, priority=True),
        lambda q: q.enqueue("ok", {"x": float("nan")}, None),
        lambda q: q.enqueue("ok", {}, None, run_after=dt.datetime(2026, 1, 1)),
        lambda q: q.enqueue("ok", {}, None, max_attempts=0),
        lambda q: q.claim("ok", "w"),
        lambda q: q.claim([], "w"),
        lambda q: q.claim(["ok"], "has space"),
        lambda q: q.claim(["ok"], "w", lease_s=0),
        lambda q: q.park(1),
        lambda q: q.fail(1, "x", retry_in_s=-1),
    ],
)
def test_bad_arguments_are_refused(call) -> None:  # type: ignore[no-untyped-def]
    """Validation happens before any database access (the engine below never connects)."""
    from sqlalchemy import create_engine

    q = PgQueue(create_engine("postgresql+psycopg://nobody@/none?host=/nonexistent"))
    with pytest.raises(QueueError):
        call(q)

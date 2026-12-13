"""Cases: any set of documents and Excel reports, checked against a pack, with an integrity chain.

A case holds documents (every version with its sha256, recorded in the ledger), their extractions, the
results of every check (with the hashes of the document versions each one read), accepted exceptions and
field resolutions. When a document changes, every check that read it becomes stale and the case can no
longer be approved until it is checked again. A case is approved only when every check passes or its
failure was accepted, with a reason, by a named human; disagreements between the two extraction passes
are resolved the same way.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import json
import re
import sqlite3
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from desk.integrity import expr
from desk.integrity.extract import Extraction, FieldResult, Reading, SecondPass, classify, extract, read_lines
from desk.integrity.pack import Pack, RuleDef

PASS, FAIL, MISSING, NA, STALE = "pass", "fail", "missing", "not_applicable", "stale"
MIN_REASON = 10


class CaseError(ValueError):
    """A request the case refuses (said to the person or bot as is)."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


@dataclass
class Check:
    id: str
    title: str
    status: str
    severity: str
    detail: dict[str, Any]
    inputs: dict[str, str]  # document name -> sha256 it read

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "severity": self.severity,
            "detail": self.detail,
            "inputs": self.inputs,
        }


# ---------------------------------------------------------------------------- evaluating


def doc_ids_in(src: str, ids: set[str]) -> set[str]:
    return {t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", src) if t in ids}


def build_scope(
    pack: Pack, extractions: Mapping[str, Extraction]
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """The rules' view of a case: each type's first document, ``docs.TYPE`` all of them, tolerances, lookups."""
    by_type: dict[str, list[tuple[str, Extraction]]] = {}
    for name, ex in sorted(extractions.items()):
        by_type.setdefault(ex.doc_type, []).append((name, ex))
    scope: dict[str, Any] = {"tol": dict(pack.tolerances), "lookups": pack.lookups, "docs": {}}
    names: dict[str, list[str]] = {}
    for t, items in by_type.items():
        vals = [ex.values() for _n, ex in items]
        scope[t] = vals[0]
        scope["docs"][t] = vals
        names[t] = [n for n, _ex in items]
    return scope, names


def evaluate_rule(
    pack: Pack, rule: RuleDef, scope: dict[str, Any], present: set[str]
) -> tuple[str, dict[str, Any]]:
    src = rule.compiled()
    needs = doc_ids_in(src, {d.id for d in pack.document_types})
    missing_types = sorted(needs - present)
    if missing_types:
        return NA, {"needs": missing_types}
    ev = expr.Evaluator(scope, default_tol=float(pack.tolerances.get("default", 0.01)))
    try:
        res = ev.eval(src)
        shown = {e: _plain(ev.eval(e)) for e in rule.explain}
    except expr.ExprError as e:
        return FAIL, {"error": f"the rule could not be evaluated: {e}"}
    status = PASS if res is True else FAIL if res is False else MISSING
    detail: dict[str, Any] = {"expr": src}
    if shown:
        detail["values"] = shown
    if rule.hint:
        detail["hint"] = rule.hint
    return status, detail


def _plain(v: Any) -> Any:
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, list):
        return [_plain(x) for x in v]
    return v


def run_checks(pack: Pack, extractions: Mapping[str, Extraction], hashes: Mapping[str, str]) -> list[Check]:
    scope, names = build_scope(pack, extractions)
    present = set(names)
    out: list[Check] = []
    # extraction: the two passes disagree, or a required field could not be read
    for name, ex in sorted(extractions.items()):
        dt_ = pack.doc_type(ex.doc_type)
        for path, f in ex.disagreements():
            if f.resolved_by:
                continue
            out.append(
                Check(
                    f"extract:{name}:{path}",
                    f"{dt_.name} {name}: two readings of {path} disagree",
                    FAIL,
                    "error",
                    {"field": path, "a": _reading(f.a), "b": _reading(f.b)},
                    {name: hashes.get(name, "")},
                )
            )
        for fd in dt_.fields:
            if (
                fd.required
                and ex.fields.get(fd.name)
                and ex.fields[fd.name].value is None
                and ex.fields[fd.name].agree
            ):
                out.append(
                    Check(
                        f"required:{name}:{fd.name}",
                        f"{dt_.name} {name}: {fd.name} not found",
                        FAIL,
                        "error",
                        {"labels": fd.labels},
                        {name: hashes.get(name, "")},
                    )
                )
    for rule in pack.rules:
        status, detail = evaluate_rule(pack, rule, scope, present)
        needs = doc_ids_in(rule.compiled(), {d.id for d in pack.document_types})
        inputs = {n: hashes.get(n, "") for t in sorted(needs) for n in names.get(t, [])}
        out.append(Check(f"rule:{rule.id}", rule.title, status, rule.severity, detail, inputs))
    return out


def _reading(r: Reading | None) -> dict[str, Any] | None:
    return (
        None
        if r is None
        else {"value": r.value, "raw": r.raw, "citation": r.citation.as_dict() if r.citation else None}
    )


# ---------------------------------------------------------------------------- the store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (id TEXT PRIMARY KEY, title TEXT, pack_id TEXT, pack_json TEXT, status TEXT,
  created_at TEXT, created_by TEXT, approved_by TEXT, approved_at TEXT, checked_at TEXT);
CREATE TABLE IF NOT EXISTS documents (case_id TEXT, name TEXT, version INTEGER, sha256 TEXT, size INTEGER,
  kind TEXT, doc_type TEXT, added_at TEXT, added_by TEXT, current INTEGER, data BLOB,
  PRIMARY KEY (case_id, name, version));
CREATE TABLE IF NOT EXISTS extractions (case_id TEXT, name TEXT, sha256 TEXT, json TEXT, PRIMARY KEY (case_id, name));
CREATE TABLE IF NOT EXISTS checks (case_id TEXT, check_id TEXT, json TEXT, PRIMARY KEY (case_id, check_id));
CREATE TABLE IF NOT EXISTS exceptions (case_id TEXT, check_id TEXT, reason TEXT, by TEXT, at TEXT, inputs TEXT,
  PRIMARY KEY (case_id, check_id));
CREATE TABLE IF NOT EXISTS resolutions (case_id TEXT, name TEXT, field TEXT, value TEXT, by TEXT, at TEXT,
  sha256 TEXT, PRIMARY KEY (case_id, name, field));
CREATE TABLE IF NOT EXISTS reconciliations (case_id TEXT, name TEXT, json TEXT, PRIMARY KEY (case_id, name));
"""


class CaseStore:
    def __init__(
        self, path: str | Path, ledger: Any | None = None, second_pass: SecondPass | None = None
    ) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.ledger = ledger
        self.second_pass = second_pass
        with self.lock:
            self.db.executescript(_SCHEMA)

    # -- cases ----------------------------------------------------------------

    def create(self, pack: Pack, title: str, by: str) -> str:
        if pack.status != "approved":
            raise CaseError(
                f"pack {pack.id} is a draft: a named human approves it before it is used for checks"
            )
        cid = "case_" + uuid.uuid4().hex[:12]
        with self.lock:
            self.db.execute(
                "INSERT INTO cases (id, title, pack_id, pack_json, status, created_at, created_by) VALUES (?, ?, ?, ?, 'open', ?, ?)",
                (cid, title[:200], pack.id, pack.model_dump_json(), now(), by),
            )
        self._log(by, "integrity.case_create", cid, detail={"pack": pack.id, "title": title})
        return cid

    def pack(self, cid: str) -> Pack:
        return Pack.model_validate_json(self._case(cid)["pack_json"])

    def _case(self, cid: str) -> sqlite3.Row:
        with self.lock:
            r = self.db.execute("SELECT * FROM cases WHERE id = ?", (cid,)).fetchone()
        if not r:
            raise CaseError(f"no case {cid}")
        return r

    def list(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT id, title, pack_id, status, created_at, approved_by FROM cases ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    # -- documents ------------------------------------------------------------

    def add(self, cid: str, name: str, data: bytes, by: str, doc_type: str | None = None) -> dict[str, Any]:
        """Add a document or report, or a new version of one. A new version makes the checks that read it stale."""
        case = self._case(cid)
        if case["status"] == "approved":
            self._set_status(cid, "open")  # a changed document reopens an approved case
        pack = self.pack(cid)
        h = sha256(data)
        kind = (
            "xlsx" if name.lower().endswith(".xlsx") else "pdf" if name.lower().endswith(".pdf") else "other"
        )
        with self.lock:
            cur = self.db.execute(
                "SELECT version, sha256 FROM documents WHERE case_id = ? AND name = ? AND current = 1",
                (cid, name),
            ).fetchone()
        if cur and cur["sha256"] == h:
            return {"name": name, "version": cur["version"], "sha256": h, "changed": False}
        dtype = doc_type
        ex: Extraction | None = None
        if kind == "pdf":
            lines = read_lines(data)
            dtype = dtype or classify(lines, pack)
            if dtype is None:
                raise CaseError(f"{name}: none of the pack's document types matches it; say which type it is")
            ex = extract(lines, pack.doc_type(dtype), name, self.second_pass)
        version = (cur["version"] + 1) if cur else 1
        with self.lock:
            self.db.execute("UPDATE documents SET current = 0 WHERE case_id = ? AND name = ?", (cid, name))
            self.db.execute(
                "INSERT INTO documents (case_id, name, version, sha256, size, kind, doc_type, added_at, added_by, current, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                (cid, name, version, h, len(data), kind, dtype, now(), by, data),
            )
            if ex is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO extractions (case_id, name, sha256, json) VALUES (?, ?, ?, ?)",
                    (cid, name, h, json.dumps(ex.as_dict())),
                )
            self.db.execute(
                "DELETE FROM resolutions WHERE case_id = ? AND name = ? AND sha256 != ?", (cid, name, h)
            )
        self._log(
            by,
            "integrity.document",
            f"{cid}/{name}",
            before=cur["sha256"] if cur else None,
            after=h,
            detail={"version": version, "doc_type": dtype},
        )
        return {"name": name, "version": version, "sha256": h, "doc_type": dtype, "changed": True}

    def documents(self, cid: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT name, version, sha256, size, kind, doc_type, added_at, added_by FROM documents WHERE case_id = ? AND current = 1 ORDER BY name",
                (cid,),
            ).fetchall()
        return [dict(r) for r in rows]

    def history(self, cid: str, name: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT version, sha256, size, added_at, added_by FROM documents WHERE case_id = ? AND name = ? ORDER BY version",
                (cid, name),
            ).fetchall()
        return [dict(r) for r in rows]

    def data(self, cid: str, name: str) -> bytes:
        with self.lock:
            r = self.db.execute(
                "SELECT data FROM documents WHERE case_id = ? AND name = ? AND current = 1", (cid, name)
            ).fetchone()
        if not r:
            raise CaseError(f"no document {name} in {cid}")
        return bytes(r["data"])

    def extractions(self, cid: str) -> dict[str, Extraction]:
        with self.lock:
            rows = self.db.execute("SELECT name, json FROM extractions WHERE case_id = ?", (cid,)).fetchall()
            res = self.db.execute(
                "SELECT name, field, value, by FROM resolutions WHERE case_id = ?", (cid,)
            ).fetchall()
        current = {d["name"] for d in self.documents(cid)}
        out = {r["name"]: _ex_from(json.loads(r["json"])) for r in rows if r["name"] in current}
        for r in res:
            ex = out.get(r["name"])
            if ex is not None:
                _apply_resolution(ex, r["field"], json.loads(r["value"]), r["by"])
        return out

    # -- checking -------------------------------------------------------------

    def check(self, cid: str, by: str = "desk") -> list[Check]:
        pack = self.pack(cid)
        docs = self.documents(cid)
        hashes = {d["name"]: d["sha256"] for d in docs}
        checks = run_checks(pack, self.extractions(cid), hashes)
        from desk.integrity.reconcile import reconcile

        scope, _names = build_scope(pack, self.extractions(cid))
        recons = []
        for d in docs:
            if d["kind"] != "xlsx":
                continue
            for rep in pack.reports:
                if fnmatch.fnmatch(d["name"], rep.match):
                    rec = reconcile(
                        self.data(cid, d["name"]),
                        rep,
                        scope,
                        d["name"],
                        default_tol=float(pack.tolerances.get("default", 0.01)),
                    )
                    recons.append(rec)
                    bad = [c for c in rec["cells"] if c["status"] in ("mismatch", "missing_source")]
                    needs = sorted(
                        {
                            t
                            for c in rec["cells"]
                            for t in doc_ids_in(c["expr"], {x.id for x in pack.document_types})
                        }
                    )
                    inputs = {
                        d["name"]: d["sha256"],
                        **{n: hashes[n] for n in _names_for(scope, needs, hashes, self.extractions(cid))},
                    }
                    checks.append(
                        Check(
                            f"report:{d['name']}:{rep.name}",
                            f"Report {d['name']} matches its source documents",
                            FAIL if bad else PASS,
                            "error",
                            {
                                "mismatches": bad[:50],
                                "unmapped": [c for c in rec["cells"] if c["status"] == "unmapped"][:50],
                            },
                            inputs,
                        )
                    )
        with self.lock:
            self.db.execute("DELETE FROM checks WHERE case_id = ?", (cid,))
            for c in checks:
                self.db.execute(
                    "INSERT INTO checks (case_id, check_id, json) VALUES (?, ?, ?)",
                    (cid, c.id, json.dumps(c.as_dict())),
                )
            self.db.execute("DELETE FROM reconciliations WHERE case_id = ?", (cid,))
            for rec in recons:
                self.db.execute(
                    "INSERT INTO reconciliations (case_id, name, json) VALUES (?, ?, ?)",
                    (cid, rec["file"], json.dumps(rec)),
                )
            self.db.execute("UPDATE cases SET checked_at = ? WHERE id = ?", (now(), cid))
        failing = [c.id for c in checks if c.status in (FAIL, MISSING)]
        self._log(
            by,
            "integrity.check",
            cid,
            ok=not failing,
            detail={"checks": len(checks), "failing": failing[:100], "inputs": hashes},
        )
        return checks

    def results(self, cid: str) -> list[dict[str, Any]]:
        """The stored checks, each marked stale if a document it read has changed since, with any exception."""
        hashes = {d["name"]: d["sha256"] for d in self.documents(cid)}
        with self.lock:
            rows = self.db.execute(
                "SELECT json FROM checks WHERE case_id = ? ORDER BY check_id", (cid,)
            ).fetchall()
            exc = {
                r["check_id"]: dict(r)
                for r in self.db.execute("SELECT * FROM exceptions WHERE case_id = ?", (cid,)).fetchall()
            }
        out = []
        for r in rows:
            c = json.loads(r["json"])
            changed = sorted(n for n, h in c["inputs"].items() if hashes.get(n) != h)
            if changed:
                c["status_when_checked"], c["status"], c["changed"] = c["status"], STALE, changed
            e = exc.get(c["id"])
            if e:
                valid = json.loads(e["inputs"]) == c["inputs"] and not changed
                c["exception"] = {"reason": e["reason"], "by": e["by"], "at": e["at"], "valid": valid}
            out.append(c)
        return out

    def reconciliations(self, cid: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute("SELECT json FROM reconciliations WHERE case_id = ?", (cid,)).fetchall()
        return [json.loads(r["json"]) for r in rows]

    # -- humans ---------------------------------------------------------------

    def accept_exception(self, cid: str, check_id: str, reason: str, by: str) -> dict[str, Any]:
        """A named human accepts a failing check, with a reason. It lapses if a document it read changes."""
        if not by or by.startswith(("bot:", "agent:")) or by in ("desk", "unknown"):
            raise CaseError("an exception is accepted by a named human, not a bot")
        if len(reason.strip()) < MIN_REASON:
            raise CaseError(f"say why the exception is acceptable (at least {MIN_REASON} characters)")
        c = next((x for x in self.results(cid) if x["id"] == check_id), None)
        if c is None:
            raise CaseError(f"no check {check_id} in {cid}")
        if c["status"] == STALE:
            raise CaseError("a document this check read has changed: check the case again first")
        if c["status"] == PASS:
            raise CaseError("the check passes; there is nothing to accept")
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO exceptions (case_id, check_id, reason, by, at, inputs) VALUES (?, ?, ?, ?, ?, ?)",
                (cid, check_id, reason.strip()[:2000], by, now(), json.dumps(c["inputs"])),
            )
        self._log(by, "integrity.exception", cid, detail={"check": check_id, "reason": reason.strip()[:500]})
        return {"check": check_id, "accepted_by": by}

    def resolve_field(self, cid: str, name: str, field: str, value: Any, by: str) -> None:
        """A human picks the right value where the two readings disagree (it holds for this version only)."""
        if not by or by.startswith(("bot:", "agent:")):
            raise CaseError("a disagreement is resolved by a named human")
        h = next((d["sha256"] for d in self.documents(cid) if d["name"] == name), None)
        if h is None:
            raise CaseError(f"no document {name}")
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO resolutions (case_id, name, field, value, by, at, sha256) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cid, name, field, json.dumps(value), by, now(), h),
            )
        self._log(by, "integrity.resolve", f"{cid}/{name}", detail={"field": field, "value": value})

    def blockers(self, cid: str) -> list[dict[str, Any]]:
        res = self.results(cid)
        if not res:
            return [{"id": "case", "why": "the case has not been checked"}]
        out = []
        for c in res:
            if c["status"] in (PASS, NA):
                continue
            e = c.get("exception")
            if e and e["valid"] and c["status"] != STALE:
                continue
            why = {
                STALE: "a document it read changed since it ran",
                MISSING: "data it needs is missing",
                FAIL: "it fails",
            }.get(c["status"], c["status"])
            if c["severity"] == "warning" and c["status"] == FAIL:
                continue
            out.append({"id": c["id"], "title": c["title"], "why": why})
        return out

    def approve(self, cid: str, by: str) -> dict[str, Any]:
        if not by or by.startswith(("bot:", "agent:")) or by in ("desk", "unknown"):
            raise CaseError("a case is approved by a named human, not a bot")
        b = self.blockers(cid)
        if b:
            raise CaseError(
                f"the case cannot be approved: {len(b)} check(s) neither pass nor have an accepted exception ({', '.join(x['id'] for x in b[:5])})"
            )
        with self.lock:
            self.db.execute(
                "UPDATE cases SET status = 'approved', approved_by = ?, approved_at = ? WHERE id = ?",
                (by, now(), cid),
            )
        hashes = {d["name"]: d["sha256"] for d in self.documents(cid)}
        self._log(by, "integrity.approve", cid, detail={"documents": hashes})
        return {"case": cid, "approved_by": by, "documents": hashes}

    def summary(self, cid: str) -> dict[str, Any]:
        c = dict(self._case(cid))
        c.pop("pack_json", None)
        res = self.results(cid)
        counts: dict[str, int] = {}
        for r in res:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        return {**c, "documents": self.documents(cid), "counts": counts, "blockers": self.blockers(cid)}

    def _set_status(self, cid: str, status: str) -> None:
        with self.lock:
            self.db.execute(
                "UPDATE cases SET status = ?, approved_by = NULL, approved_at = NULL WHERE id = ?",
                (status, cid),
            )

    def _log(
        self,
        actor: str,
        action: str,
        path: str,
        *,
        before: str | None = None,
        after: str | None = None,
        ok: bool = True,
        detail: dict[str, Any] | None = None,
    ) -> None:
        if self.ledger is not None:
            self.ledger.record(
                actor=actor,
                tool="integrity",
                action=action,
                path=path,
                before_sha256=before,
                after_sha256=after,
                ok=ok,
                detail=detail,
            )


def _names_for(
    scope: dict[str, Any], types: list[str], hashes: Mapping[str, str], exs: Mapping[str, Extraction]
) -> list[str]:
    return [n for n, ex in exs.items() if ex.doc_type in types and n in hashes]


def _ex_from(d: dict[str, Any]) -> Extraction:
    from desk.integrity.extract import Citation

    def rd(x: dict[str, Any] | None) -> Reading | None:
        if not x:
            return None
        c = x.get("citation")
        return Reading(
            x["value"], x["raw"], Citation(c["file"], c["page"], tuple(c["box"]), c["text"]) if c else None
        )  # type: ignore[arg-type]

    def fr(x: dict[str, Any]) -> FieldResult:
        return FieldResult(x["name"], x["value"], rd(x["a"]), rd(x["b"]), x["agree"], x.get("resolved_by"))

    ex = Extraction(d["file"], d["doc_type"])
    ex.fields = {k: fr(v) for k, v in d["fields"].items()}
    ex.tables = {t: [{k: fr(c) for k, c in row.items()} for row in rows] for t, rows in d["tables"].items()}
    return ex


def _apply_resolution(ex: Extraction, field: str, value: Any, by: str) -> None:
    m = re.fullmatch(r"([a-z0-9_]+)\[(\d+)\]\.([a-z0-9_]+)", field)
    target: FieldResult | None
    if m:
        rows = ex.tables.get(m.group(1), [])
        k = int(m.group(2)) - 1
        target = rows[k].get(m.group(3)) if 0 <= k < len(rows) else None
    else:
        target = ex.fields.get(field)
    if target is not None:
        target.value, target.agree, target.resolved_by = value, True, by


Factory = Callable[[], CaseStore]

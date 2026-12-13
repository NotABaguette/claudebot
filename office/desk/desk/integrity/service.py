"""The integrity desk as a service: the team's packs (built-in examples plus their own) and its cases.

Who may do what is decided here, not in a prompt:
- bots (and anyone without a named human identity) can read packs, draft packs, create cases, add
  documents, run checks and fetch reports;
- only a named human (Forge sends ``x-forge-user`` for a signed-in person) approves a pack, accepts an
  exception, resolves a disagreement between the two readings, or approves a case.
"""

from __future__ import annotations

import base64
import datetime as dt
import sqlite3
import threading
from pathlib import Path
from typing import Any

from desk.integrity import draft as drafting
from desk.integrity.case import CaseError, CaseStore
from desk.integrity.pack import Pack, builtin_packs, dump_pack, load_pack
from desk.integrity.reconcile import annotated_copy
from desk.integrity.report import field_rows, pdf_report, xlsx_report


class IntegrityService:
    def __init__(self, data_dir: str | Path, ledger: Any | None = None) -> None:
        self.dir = Path(data_dir)
        memory = str(data_dir) == ":memory:"
        if not memory:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.cases = CaseStore(":memory:" if memory else self.dir / "cases.sqlite", ledger=ledger)
        self.db = sqlite3.connect(
            ":memory:" if memory else str(self.dir / "packs.sqlite"),
            check_same_thread=False,
            isolation_level=None,
        )
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.ledger = ledger
        with self.lock:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS packs (id TEXT PRIMARY KEY, yaml TEXT, status TEXT, updated_at TEXT, updated_by TEXT)"
            )
        self.builtins = builtin_packs()

    # -- packs ----------------------------------------------------------------

    def packs(self) -> list[dict[str, Any]]:
        out = {
            pid: {
                "id": pid,
                "name": p.name,
                "status": p.status,
                "version": p.version,
                "builtin": True,
                "document_types": [d.id for d in p.document_types],
                "rules": len(p.rules),
            }
            for pid, p in self.builtins.items()
        }
        with self.lock:
            for r in self.db.execute("SELECT * FROM packs").fetchall():
                p = load_pack(r["yaml"])
                out[p.id] = {
                    "id": p.id,
                    "name": p.name,
                    "status": p.status,
                    "version": p.version,
                    "builtin": False,
                    "document_types": [d.id for d in p.document_types],
                    "rules": len(p.rules),
                    "updated_by": r["updated_by"],
                }
        return sorted(out.values(), key=lambda x: (x["builtin"], x["id"]))

    def pack(self, pid: str) -> Pack:
        with self.lock:
            r = self.db.execute("SELECT yaml FROM packs WHERE id = ?", (pid,)).fetchone()
        if r:
            return load_pack(r["yaml"])
        if pid in self.builtins:
            return self.builtins[pid]
        raise CaseError(f"no pack {pid}")

    def save_pack(self, text: str, actor: str, human: str | None) -> Pack:
        """Save a team pack (YAML or JSON). A bot's save is always a draft; a human's keeps its status."""
        p = load_pack(text)
        if p.id in self.builtins:
            raise CaseError(f"{p.id} is a built-in example: save your copy under another id")
        if not human:
            p = p.model_copy(update={"status": "draft", "approved_by": None})
        elif p.status == "approved" and not p.approved_by:
            p = p.model_copy(update={"approved_by": human})
        self._put(p, human or actor)
        return p

    def draft_pack(self, pack_id: str, name: str, samples: list[tuple[str, bytes]], actor: str) -> Pack:
        p = drafting.draft_pack(samples, pack_id, name)
        if p.id in self.builtins:
            raise CaseError(f"{p.id} is a built-in example: pick another id")
        self._put(p, actor)
        return p

    def approve_pack(self, pid: str, human: str | None) -> Pack:
        if not human:
            raise CaseError("a pack is approved by a named human, not a bot")
        p = drafting.approve_pack(self.pack(pid), human)
        self._put(p, human)
        return p

    def _put(self, p: Pack, by: str) -> None:
        now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
        with self.lock:
            self.db.execute(
                "INSERT OR REPLACE INTO packs (id, yaml, status, updated_at, updated_by) VALUES (?, ?, ?, ?, ?)",
                (p.id, dump_pack(p), p.status, now, by),
            )
        if self.ledger is not None:
            self.ledger.record(
                actor=by,
                tool="integrity",
                action="integrity.pack_save",
                path=f"pack:{p.id}",
                detail={"status": p.status, "version": p.version},
            )

    def pack_yaml(self, pid: str) -> str:
        return dump_pack(self.pack(pid))

    # -- cases ----------------------------------------------------------------

    def create_case(self, pack_id: str, title: str, actor: str) -> dict[str, Any]:
        cid = self.cases.create(self.pack(pack_id), title, actor)
        return self.cases.summary(cid)

    def add_document(
        self, cid: str, name: str, data: bytes, actor: str, doc_type: str | None = None
    ) -> dict[str, Any]:
        return self.cases.add(cid, name, data, actor, doc_type)

    def check(self, cid: str, actor: str) -> dict[str, Any]:
        self.cases.check(cid, actor)
        return self.case(cid)

    def case(self, cid: str) -> dict[str, Any]:
        return {
            **self.cases.summary(cid),
            "checks": self.cases.results(cid),
            "reconciliations": self.cases.reconciliations(cid),
        }

    def extraction(self, cid: str) -> list[dict[str, Any]]:
        return field_rows(self.cases.extractions(cid))

    def accept(self, cid: str, check_id: str, reason: str, human: str | None) -> dict[str, Any]:
        if not human:
            raise CaseError("an exception is accepted by a named human, not a bot")
        return self.cases.accept_exception(cid, check_id, reason, human)

    def resolve(self, cid: str, name: str, field: str, value: Any, human: str | None) -> dict[str, Any]:
        if not human:
            raise CaseError("a disagreement is resolved by a named human, not a bot")
        self.cases.resolve_field(cid, name, field, value, human)
        return self.check(cid, human)

    def approve(self, cid: str, human: str | None) -> dict[str, Any]:
        if not human:
            raise CaseError("a case is approved by a named human, not a bot")
        return self.cases.approve(cid, human)

    def report_pdf(self, cid: str) -> bytes:
        return pdf_report(self.cases.summary(cid), self.cases.results(cid), self.cases.reconciliations(cid))

    def report_xlsx(self, cid: str) -> bytes:
        return xlsx_report(
            self.cases.summary(cid),
            self.cases.results(cid),
            self.cases.reconciliations(cid),
            self.extraction(cid),
        )

    def annotated(self, cid: str, name: str) -> bytes:
        rec = next((r for r in self.cases.reconciliations(cid) if r["file"] == name), None)
        if rec is None:
            raise CaseError(f"{name} has not been reconciled: run the checks first")
        return annotated_copy(self.cases.data(cid, name), rec)

    def review_items(self, cid: str) -> list[dict[str, Any]]:
        """One decision per blocker, for the team's board: the question, the options, the recommended one."""
        checks = {c["id"]: c for c in self.cases.results(cid)}
        out = []
        for b in self.cases.blockers(cid):
            c = checks.get(b["id"], {})
            kind = b["id"].split(":", 1)[0]
            if kind == "extract":
                opts = ["Use pass A's reading", "Use pass B's reading", "Neither: I'll enter the right value"]
                rec = 0
            elif kind == "report":
                opts = [
                    "Correct the Excel report",
                    "The documents are wrong: request corrected documents",
                    "Accept as an exception (with a reason)",
                ]
                rec = 0
            elif b["why"].startswith("a document"):
                opts = ["Re-run the checks on the new version", "Leave it for now"]
                rec = 0
            else:
                opts = [
                    "Request a corrected document from the issuer",
                    "Accept as an exception (with a reason)",
                    "Correct the Excel report instead",
                ]
                rec = 0
            out.append(
                {
                    "check": b["id"],
                    "title": c.get("title", b.get("title", b["id"])),
                    "why": b["why"],
                    "values": c.get("detail", {}).get("values"),
                    "question": f"{c.get('title', b['id'])}: {b['why']}. What should happen?",
                    "options": opts,
                    "recommended": rec,
                }
            )
        return out


def b64(data: str) -> bytes:
    return base64.b64decode(data, validate=True)

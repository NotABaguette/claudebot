"""The office pipeline behind the MCP tools: confine the path to the desk's folder, download, read or
change the file with the Desk's own readers and patcher, upload with an ETag guard, check the result and
write the ledger.

Paths a bot sees are relative to the desk's folder root ("/Budget/2026.xlsx"); it can neither name nor
learn anything outside it. Writes never overwrite blindly: an edit uploads with If-Match on the ETag it
read (or the one the bot passes as ``expected_etag`` from an earlier read), a create uses If-None-Match.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any

from desk.interfaces import DeskError, LibraryClient, LibraryNotFound, LibraryStat
from desk.ledger.ledger import Ledger
from desk.nc.client import check_path
from desk.pipeline import formats
from desk.pipeline.sessions import EditSessions
from desk.quality import checks
from desk.types import FileVersionRef, ReasonCode

MAX_EDITS = 500
MAX_WRITE_BYTES = 20 * 1024 * 1024
SEARCH_NODES = 3000


class Office:
    def __init__(
        self,
        client: LibraryClient,
        root: str,
        ledger: Ledger,
        actor: str = "unknown",
        sessions: EditSessions | None = None,
    ) -> None:
        self.client = client
        self.sessions = sessions
        self.root = check_path(root or "/")
        self.ledger = ledger
        self.actor = actor

    # ------------------------------------------------------------------ paths

    def abs(self, rel: str | None) -> str:
        return self.client.resolve_in_folder(self.root, rel)

    def rel(self, abs_path: str) -> str:
        if self.root == "/":
            return abs_path
        return "/" if abs_path == self.root else abs_path[len(self.root) :]

    def _view(self, s: LibraryStat) -> dict[str, Any]:
        out: dict[str, Any] = {
            "path": self.rel(s.path),
            "type": "folder" if s.is_folder else "file",
            "etag": s.etag,
            "modified": s.modified_at.isoformat(timespec="seconds"),
        }
        if not s.is_folder:
            out.update(size=s.size, media_type=s.media_type, kind=formats.kind_of(s.path))
        if s.locked_by:
            out["locked_by"] = s.locked_by
        return out

    def _file_ref(self, st: LibraryStat, data: bytes) -> FileVersionRef:
        return FileVersionRef(
            file_id=f"fil_nc{st.nc_file_id}",
            version_id=f"fv_{(st.etag or 'x')[:40]}",
            sha256=checks.sha256(data),
            name=st.path.rsplit("/", 1)[-1][:255] or None,
        )

    # ------------------------------------------------------------------ read

    def list(self, path: str | None = None) -> dict[str, Any]:
        p = self.abs(path)
        items = sorted(self.client.list(p, 1), key=lambda s: (not s.is_folder, s.path.lower()))
        return {
            "path": self.rel(p),
            "items": [self._view(s) for s in items[:1000]],
            "more": len(items) > 1000,
        }

    def search(self, query: str, path: str | None = None, limit: int = 50) -> dict[str, Any]:
        words = [w for w in query.lower().split() if w]
        if not words:
            raise formats.refuse(ReasonCode.invalid_library_path, "say what to search for")
        limit = max(1, min(limit, 200))
        start = self.abs(path)
        hits: list[dict[str, Any]] = []
        queue, seen = deque([start]), 0
        while queue and len(hits) < limit and seen < SEARCH_NODES:
            folder = queue.popleft()
            for s in self.client.list(folder, 1):
                seen += 1
                name = s.path.lower()
                if all(w in name for w in words):
                    hits.append(self._view(s))
                if s.is_folder:
                    queue.append(s.path)
        return {"query": query, "results": hits[:limit], "complete": not queue and seen < SEARCH_NODES}

    def info(self, path: str) -> dict[str, Any]:
        p = self.abs(path)
        st = self.client.stat(p)
        out = self._view(st)
        if not st.is_folder:
            try:
                out["versions"] = len(self.client.versions(p))
            except DeskError:
                out["versions"] = None
            out["history"] = self.ledger.entries(path=p, limit=5)
        return out

    def _get(self, path: str) -> tuple[str, LibraryStat, bytes, str]:
        p = self.abs(path)
        st = self.client.stat(p)
        if st.is_folder:
            raise formats.refuse(ReasonCode.unsupported_media_type, "that is a folder; use office_list")
        data, etag = self.client.download_with_etag(p)  # type: ignore[attr-defined]
        return p, st, data, etag or st.etag

    def read(
        self,
        path: str,
        *,
        sheet: str | None = None,
        cell_range: str | None = None,
        first_page: int = 1,
        max_pages: int = 10,
        max_chars: int = 50_000,
    ) -> dict[str, Any]:
        p, st, data, etag = self._get(path)
        kind = formats.kind_of(p)
        out: dict[str, Any] = {"path": self.rel(p), "kind": kind, "etag": etag, "size": len(data)}
        if kind == "xlsx":
            out.update(formats.xlsx_read(data, self._file_ref(st, data), sheet, cell_range))
        elif kind == "pdf":
            out.update(formats.pdf_text(data, first_page, max_pages))
        elif kind == "docx":
            out["text"], out["truncated"] = formats.clip(formats.docx_text(data), max_chars)
        elif kind == "text":
            out["text"], out["truncated"] = formats.clip(formats.decode_text(data), max_chars)
        else:
            raise formats.refuse(ReasonCode.unsupported_media_type, "this file type cannot be read as text")
        return out

    def convert(
        self, path: str, to: str, *, sheet: str | None = None, max_chars: int = 100_000
    ) -> dict[str, Any]:
        """Convert without writing: xlsx -> csv, docx/pdf/xlsx -> text. Save the result with office_write."""
        p, _st, data, etag = self._get(path)
        kind = formats.kind_of(p)
        if kind == "xlsx" and to in ("csv", "text"):
            s, text = formats.xlsx_to_csv(data, sheet)
            extra: dict[str, Any] = {"sheet": s}
        elif kind == "docx" and to == "text":
            text, extra = formats.docx_text(data), {}
        elif kind == "pdf" and to == "text":
            res = formats.pdf_text(data, 1, 100)
            text = "\n\f\n".join(pg["text"] for pg in res["pages"])
            extra = {"page_count": res["page_count"], "more_pages": res["more"]}
        else:
            raise formats.refuse(ReasonCode.unsupported_media_type, f"cannot convert {kind} to {to}")
        text, cut = formats.clip(text, max_chars)
        return {
            "path": self.rel(p),
            "from": kind,
            "to": to,
            "etag": etag,
            "content": text,
            "truncated": cut,
            **extra,
        }

    def history(self, path: str | None = None, limit: int = 20) -> dict[str, Any]:
        if path:
            entries = self.ledger.entries(path=self.abs(path), limit=limit)
        else:
            entries = self.ledger.entries(prefix=self.root, limit=limit)
        for e in entries:
            e["path"] = self.rel(e["path"])
        return {"entries": entries}

    # ------------------------------------------------------------------ write

    def _finish(
        self,
        tool: str,
        action: str,
        p: str,
        data: bytes,
        kind: str,
        *,
        before: tuple[str | None, str | None] = (None, None),
        if_match: str | None = None,
        create_only: bool = False,
        detail: dict[str, Any] | None = None,
        edits: Sequence[Mapping[str, Any]] | None = None,
        editor: bool = False,
    ) -> dict[str, Any]:
        who = self.sessions.who(self.rel(p)) if self.sessions and not create_only and not editor else None
        if who:
            raise formats.refuse(
                ReasonCode.file_locked,
                f"this file is open in the live editor ({who}); queue the change with Forge's"
                " office_queue_edit tool: it is applied when the editors close, with conflict checks",
            )
        if len(data) > MAX_WRITE_BYTES:
            raise formats.refuse(
                ReasonCode.file_too_large, "the file would be too large", limit=MAX_WRITE_BYTES
            )
        st = self.client.upload(p, data, if_match, create_only=create_only)  # type: ignore[call-arg]
        results = [checks.check_round_trip(self.client, p, data), checks.check_readable(data, kind)]
        if edits:
            results.append(checks.check_xlsx_cells(data, edits))
        ok = all(c["ok"] for c in results)
        entry = self.ledger.record(
            actor=self.actor,
            tool=tool,
            action=action,
            path=p,
            before_sha256=before[0],
            after_sha256=checks.sha256(data),
            before_etag=before[1],
            after_etag=st.etag,
            ok=ok,
            detail={**(detail or {}), "checks": results},
        )
        return {
            "path": self.rel(p),
            "etag": st.etag,
            "size": st.size,
            "checks_passed": ok,
            "checks": results,
            "ledger_seq": entry["seq"],
        }

    def write_text(self, path: str, content: str, expected_etag: str | None = None) -> dict[str, Any]:
        """Create or replace a text file (txt, md, csv, json ...)."""
        p = self.abs(path)
        if formats.kind_of(p) != "text":
            raise formats.refuse(
                ReasonCode.unsupported_media_type, "office_write is for text files; use office_create"
            )
        data = content.encode("utf-8")
        try:
            st = self.client.stat(p)
            old, etag = self.client.download_with_etag(p)  # type: ignore[attr-defined]
            if expected_etag and expected_etag.strip('"') != (etag or st.etag):
                raise formats.refuse(ReasonCode.file_changed_since_base, "the file changed since you read it")
            return self._finish(
                "office_write", "replace", p, data, "text",
                before=(checks.sha256(old), etag or st.etag), if_match=etag or st.etag,
                detail={"bytes_before": len(old), "bytes_after": len(data)},
            )  # fmt: skip
        except LibraryNotFound:
            return self._finish(
                "office_write", "create", p, data, "text", create_only=True, detail={"bytes_after": len(data)}
            )

    def create(
        self,
        path: str,
        *,
        text: str | None = None,
        sheets: Mapping[str, Sequence[Sequence[Any]]] | None = None,
    ) -> dict[str, Any]:
        """Create a new xlsx (from ``sheets``), docx or text file (from ``text``). Never overwrites."""
        p = self.abs(path)
        kind = formats.kind_of(p)
        if kind == "xlsx":
            data = formats.xlsx_create(sheets or {"Sheet1": []})
            detail: dict[str, Any] = {"sheets": list((sheets or {"Sheet1": []}).keys())}
        elif kind == "docx":
            data = formats.docx_create(text or "")
            detail = {"chars": len(text or "")}
        elif kind == "text":
            data = (text or "").encode("utf-8")
            detail = {"bytes": len(data)}
        else:
            raise formats.refuse(ReasonCode.unsupported_media_type, "create .xlsx, .docx or a text file")
        return self._finish("office_create", "create", p, data, kind, create_only=True, detail=detail)

    def download(self, path: str) -> tuple[str, bytes]:
        """The bytes of a file (for the integrity desk), with its path from the shared root."""
        p, _st, data, _etag = self._get(path)
        return self.rel(p), data

    def save_new(self, path: str, data: bytes, tool: str = "integrity_report") -> dict[str, Any]:
        """Upload generated bytes (a report, an annotated copy) as a NEW file. Never overwrites."""
        p = self.abs(path)
        return self._finish(
            tool, "create", p, data, formats.kind_of(p), create_only=True, detail={"bytes": len(data)}
        )

    def put_bytes(
        self,
        path: str,
        data: bytes,
        if_match: str | None,
        *,
        create_only: bool = False,
        tool: str = "coedit_save",
    ) -> dict[str, Any]:
        """The live editor's save (or a conflict copy): a new Nextcloud version guarded by If-Match, or a new
        file. Allowed while the file is open in the editor: it is the editor writing."""
        p = self.abs(path)
        if not create_only and not if_match:
            raise formats.refuse(ReasonCode.file_changed_since_base, "a save needs the ETag it was based on")
        match = None if create_only or not if_match else if_match.strip('"')
        return self._finish(
            tool, "create" if create_only else "edit", p, data, formats.kind_of(p),
            before=(None, match), if_match=match, create_only=create_only, editor=True,
            detail={"bytes": len(data)},
        )  # fmt: skip

    def stat_view(self, path: str) -> dict[str, Any]:
        return self._view(self.client.stat(self.abs(path)))

    def xlsx_edit(
        self, path: str, edits: Sequence[Mapping[str, Any]], expected_etag: str | None = None
    ) -> dict[str, Any]:
        """Write values into cells with the X2 surgical patcher: formulas, styles and every other part of
        the package stay byte-for-byte; formula cells and merged non-anchor cells are refused."""
        if not edits:
            raise formats.refuse(ReasonCode.op_not_allowed, "no edits")
        if len(edits) > MAX_EDITS:
            raise formats.refuse(ReasonCode.bulk_above_n, f"at most {MAX_EDITS} cells per call")
        p, st, data, etag = self._get(path)
        if formats.kind_of(p) != "xlsx":
            raise formats.refuse(ReasonCode.unsupported_media_type, "office_xlsx_edit edits .xlsx workbooks")
        if expected_etag and expected_etag.strip('"') != etag:
            raise formats.refuse(ReasonCode.file_changed_since_base, "the workbook changed since you read it")
        new, report = formats.xlsx_patch(data, f"fil_nc{st.nc_file_id}", edits)
        return self._finish(
            "office_xlsx_edit", "edit", p, new, "xlsx",
            before=(checks.sha256(data), etag), if_match=etag, edits=edits,
            detail={
                "cells": [f"{e['sheet']}!{str(e['cell']).upper()}" for e in edits][:200],
                "cells_written": report.cells_written,
                "parts_changed": report.parts_changed,
            },
        )  # fmt: skip

    def mkdir(self, path: str) -> dict[str, Any]:
        p = self.abs(path)
        st = self.client.mkdir(p)  # type: ignore[attr-defined]
        self.ledger.record(
            actor=self.actor, tool="office_create_folder", action="mkdir", path=p, after_etag=st.etag
        )
        return {"path": self.rel(p), "type": "folder", "etag": st.etag}

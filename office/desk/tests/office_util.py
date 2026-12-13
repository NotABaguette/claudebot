"""A dict-backed LibraryClient for the office tests (same errors and ETag rules as NextcloudClient)."""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import itertools
from typing import Any

from desk.interfaces import LibraryConflict, LibraryNotFound, LibraryStat
from desk.nc.client import check_path, join_in_folder
from desk.types import Reason, ReasonCode

_ids = itertools.count(100)


def _r(code: ReasonCode, path: str) -> Reason:
    return Reason(code=code, message=code.value, params={"path": path})


class FakeLibrary:
    def __init__(self) -> None:
        self.files: dict[str, tuple[bytes, str, int]] = {}
        self.folders: dict[str, int] = {"/": 1}
        self.uploads: list[tuple[str, str | None, bool]] = []

    def _etag(self, data: bytes) -> str:
        return hashlib.md5(data + str(next(_ids)).encode()).hexdigest()

    def resolve_in_folder(self, folder_root: str, relative: str | None) -> str:
        return join_in_folder(folder_root, relative)

    def _stat(self, p: str) -> LibraryStat:
        now = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
        if p in self.folders:
            return LibraryStat(p, self.folders[p], True, f"d{self.folders[p]}", 0, now, None)
        if p in self.files:
            data, etag, fid = self.files[p]
            return LibraryStat(p, fid, False, etag, len(data), now, "application/octet-stream")
        raise LibraryNotFound(_r(ReasonCode.unknown_file, p))

    def stat(self, path: str) -> LibraryStat:
        return self._stat(check_path(path))

    def list(self, path: str, depth: int = 1) -> list[LibraryStat]:
        p = check_path(path)
        self._stat(p)
        pre = p.rstrip("/") + "/"
        kids = [
            k
            for k in [*self.folders, *self.files]
            if k != p and k.startswith(pre) and "/" not in k[len(pre) :]
        ]
        return [self._stat(k) for k in kids]

    def download(self, path: str) -> bytes:
        return self.download_with_etag(path)[0]

    def download_with_etag(self, path: str) -> tuple[bytes, str]:
        p = check_path(path)
        if p not in self.files:
            raise LibraryNotFound(_r(ReasonCode.unknown_file, p))
        return self.files[p][0], self.files[p][1]

    def upload(
        self, path: str, data: bytes, if_match_etag: str | None, *, create_only: bool = False
    ) -> LibraryStat:
        p = check_path(path)
        self.uploads.append((p, if_match_etag, create_only))
        parent = p.rsplit("/", 1)[0] or "/"
        if parent not in self.folders:
            raise LibraryNotFound(_r(ReasonCode.unknown_file, parent))
        cur = self.files.get(p)
        if create_only and (cur or p in self.folders):
            raise LibraryConflict(_r(ReasonCode.name_conflict, p))
        if if_match_etag and (not cur or cur[1] != if_match_etag):
            raise LibraryConflict(_r(ReasonCode.file_changed_since_base, p))
        fid = cur[2] if cur else next(_ids)
        self.files[p] = (data, self._etag(data), fid)
        return self._stat(p)

    def mkdir(self, path: str) -> LibraryStat:
        p = check_path(path)
        if p in self.folders or p in self.files:
            raise LibraryConflict(_r(ReasonCode.name_conflict, p))
        self.folders[p] = next(_ids)
        return self._stat(p)

    def versions(self, path: str) -> list[Any]:
        self.stat(path)
        return []


def make_xlsx(rows: list[list[Any]], sheet: str = "Budget") -> bytes:
    """A small workbook with a formula total, built with openpyxl."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""Live editor sessions the Desk must not write over (docs/office/COEDIT.md).

Forge opens ONLYOFFICE sessions and tells the Desk which files are open (PUT /api/v1/coedit/sessions,
refreshed on every editor callback). While a file is open, the Office tools refuse to change it with
file_locked: a bot's change goes to Forge's edit queue instead and is applied, with ETag conflict
detection, after the editors close. Only the editor's own save (PUT /api/v1/files/raw) writes then.
An entry expires after TTL without a refresh, so a lost close never locks a file for good.
"""

from __future__ import annotations

import threading
import time

TTL = 12 * 3600


class EditSessions:
    def __init__(self, ttl: float = TTL) -> None:
        self.ttl = ttl
        self._open: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(path: str) -> str:
        return "/" + path.strip().strip("/")

    def set(self, path: str, is_open: bool, by: str = "editor") -> None:
        with self._lock:
            if is_open:
                self._open[self._key(path)] = (by[:200] or "editor", time.monotonic() + self.ttl)
            else:
                self._open.pop(self._key(path), None)

    def who(self, path: str) -> str | None:
        with self._lock:
            hit = self._open.get(self._key(path))
            if hit and hit[1] < time.monotonic():
                self._open.pop(self._key(path), None)
                return None
            return hit[0] if hit else None

    def list(self) -> list[dict[str, str]]:
        with self._lock:
            now = time.monotonic()
            return [{"path": p, "by": b} for p, (b, until) in sorted(self._open.items()) if until >= now]

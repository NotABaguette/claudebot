"""NC1: the Nextcloud library client (docs/office/PLAN.md, NC1; desk.interfaces.LibraryClient).

WebDAV for files (PROPFIND, GET, PUT with If-Match, MKCOL, MOVE) and OCS for the account. Used only
inside the Desk service; bots reach it through the Desk MCP tools, never directly. Every method that
takes a path re-validates it (``check_path``) at the moment of use, and the tool layer confines it to the
desk's folder with ``resolve_in_folder`` first.

Errors are the typed ones from desk.interfaces: LibraryNotFound (404), LibraryConflict (412, a stale
ETag, or 405 when creating over an existing node), LibraryLocked (423), LibraryPermissionDenied
(401/403), PathOutsideFolder (a malformed or escaping path).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import email.utils
import unicodedata
from collections.abc import Sequence
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

import httpx

from desk.interfaces import (
    DeskError,
    LibraryConflict,
    LibraryLocked,
    LibraryNotFound,
    LibraryPermissionDenied,
    LibraryStat,
    LibraryVersion,
    PathOutsideFolder,
)
from desk.types import Reason, ReasonCode

__all__ = ["MAX_PATH", "NextcloudClient", "check_path", "join_in_folder"]

MAX_PATH = 1024
MAX_SEGMENT = 255
_BIDI = {chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C)}

_PROPS = (
    "<d:resourcetype/><d:getetag/><d:getcontentlength/><d:getlastmodified/><d:getcontenttype/>"
    "<oc:fileid/><oc:size/><nc:lock-owner/>"
)
_PROPFIND = (
    '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
    f'xmlns:nc="http://nextcloud.org/ns"><d:prop>{_PROPS}</d:prop></d:propfind>'
)
_NS = {"d": "DAV:", "oc": "http://owncloud.org/ns", "nc": "http://nextcloud.org/ns"}


def _reason(code: ReasonCode, message: str, **params: object) -> Reason:
    return Reason(
        code=code, message=message[:2000], params={k: v for k, v in params.items() if v is not None}
    )


def _bad_path(message: str, path: str) -> PathOutsideFolder:
    return PathOutsideFolder(_reason(ReasonCode.invalid_library_path, message, path=path[:300]))


def check_path(path: str) -> str:
    """Validate and canonicalise an absolute library path ("/" or "/a/b"). Raises PathOutsideFolder.

    NFC; no '.', '..' or empty segment (a trailing '/' is dropped); no backslash, control or bidi-control
    character; at most 1,024 characters and 255 per segment. Nothing is percent-decoded."""
    if not isinstance(path, str) or not path.startswith("/"):
        raise _bad_path("library paths are absolute and start with /", str(path))
    p = unicodedata.normalize("NFC", path)
    if len(p) > MAX_PATH:
        raise _bad_path("path too long", p)
    if p != "/" and p.endswith("/"):
        p = p[:-1]
    if p == "/":
        return p
    for seg in p[1:].split("/"):
        if seg in ("", ".", ".."):
            raise _bad_path("empty, '.' or '..' segment", p)
        if len(seg) > MAX_SEGMENT:
            raise _bad_path("path segment too long", p)
        if any(ch == "\\" or ord(ch) < 0x20 or ord(ch) == 0x7F or ch in _BIDI for ch in seg):
            raise _bad_path("backslash, control or bidi-control character in path", p)
    return p


def join_in_folder(folder_root: str, relative: str | None) -> str:
    """``folder_root`` + ``relative`` as one canonical absolute path inside the root, or PathOutsideFolder.

    ``relative`` may start with '/', which means the folder root (never the account root)."""
    root = check_path(folder_root)
    rel = (relative or "").strip()
    if rel in ("", "/", "."):
        return root
    rel = rel.lstrip("/")
    full = check_path((root.rstrip("/") + "/" + rel) if root != "/" else "/" + rel)
    if not (full == root or root == "/" or full.startswith(root + "/")):
        raise PathOutsideFolder(
            _reason(ReasonCode.path_outside_folder, "path is outside the folder", path=full)
        )
    return full


def _parse_time(s: str | None) -> dt.datetime:
    if not s:
        return dt.datetime.fromtimestamp(0, dt.UTC)
    try:
        return email.utils.parsedate_to_datetime(s).astimezone(dt.UTC)
    except (TypeError, ValueError):
        return dt.datetime.fromtimestamp(0, dt.UTC)


class NextcloudClient:
    """A LibraryClient over one Nextcloud account (an app password, never the login password).

    ``base_url`` is the Nextcloud root (e.g. https://cloud.example.com or http://nextcloud:8080);
    ``transport`` lets tests use httpx.MockTransport."""

    def __init__(
        self,
        base_url: str,
        user: str,
        app_password: str,
        *,
        timeout: float = 60.0,
        max_download: int = 100 * 1024 * 1024,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        u = urlsplit(base_url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query:
            raise ValueError("base_url must be a plain http(s) URL without credentials or query")
        if not user or "/" in user or not app_password:
            raise ValueError("user and app password are required")
        self.base_url = base_url.rstrip("/")
        self.user = user
        self.max_download = max_download
        self._dav_root = f"/remote.php/dav/files/{quote(user, safe='')}"
        self._http = httpx.Client(
            base_url=self.base_url,
            auth=(user, app_password),
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
            headers={"OCS-APIRequest": "true", "User-Agent": "forge-desk/1"},
        )

    # ------------------------------------------------------------------ plumbing

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> NextcloudClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _url(self, path: str) -> str:
        p = check_path(path)
        return self._dav_root + quote(p, safe="/")

    def _raise(self, r: httpx.Response, path: str) -> None:
        s = r.status_code
        if s < 400:
            return
        if s == 404:
            raise LibraryNotFound(_reason(ReasonCode.unknown_file, "not found", path=path))
        if s == 412:
            raise LibraryConflict(_reason(ReasonCode.file_changed_since_base, "the file changed", path=path))
        if s == 423:
            raise LibraryLocked(_reason(ReasonCode.file_locked, "the file is locked", path=path))
        if s == 401:
            raise LibraryPermissionDenied(
                _reason(ReasonCode.authentication_failed, "Nextcloud refused the credentials")
            )
        if s == 403:
            raise LibraryPermissionDenied(_reason(ReasonCode.op_not_allowed, "not allowed", path=path))
        if s == 405:
            raise LibraryConflict(_reason(ReasonCode.name_conflict, "already exists", path=path))
        if s == 507:
            raise DeskError(_reason(ReasonCode.file_too_large, "Nextcloud is out of space", path=path))
        raise DeskError(_reason(ReasonCode.apply_failed, f"Nextcloud answered HTTP {s}", path=path, status=s))

    def _stat_of(self, resp: ET.Element) -> LibraryStat:
        href = unquote(resp.findtext("d:href", default="", namespaces=_NS))
        rel = href.split(self._dav_root, 1)[1] if self._dav_root in href else href
        path = "/" + rel.strip("/") if rel.strip("/") else "/"
        prop = None
        for ps in resp.findall("d:propstat", _NS):
            if "200" in (ps.findtext("d:status", default="", namespaces=_NS) or ""):
                prop = ps.find("d:prop", _NS)
                break
        if prop is None:
            prop = ET.Element("prop")
        is_folder = prop.find("d:resourcetype/d:collection", _NS) is not None
        size_txt = prop.findtext("d:getcontentlength", namespaces=_NS) or prop.findtext(
            "oc:size", namespaces=_NS
        )
        return LibraryStat(
            path=unicodedata.normalize("NFC", path),
            nc_file_id=int(prop.findtext("oc:fileid", default="0", namespaces=_NS) or 0),
            is_folder=is_folder,
            etag=(prop.findtext("d:getetag", default="", namespaces=_NS) or "").strip('"'),
            size=int(size_txt or 0),
            modified_at=_parse_time(prop.findtext("d:getlastmodified", namespaces=_NS)),
            media_type=None if is_folder else prop.findtext("d:getcontenttype", namespaces=_NS),
            locked_by=prop.findtext("nc:lock-owner", namespaces=_NS) or None,
        )

    def _propfind(self, path: str, depth: int) -> list[LibraryStat]:
        r = self._http.request(
            "PROPFIND",
            self._url(path),
            headers={"Depth": str(depth), "Content-Type": "application/xml"},
            content=_PROPFIND,
        )
        self._raise(r, path)
        root = ET.fromstring(r.content)
        return [self._stat_of(x) for x in root.findall("d:response", _NS)]

    # ------------------------------------------------------------------ LibraryClient

    def resolve_in_folder(self, folder_root: str, relative: str | None) -> str:
        """Canonical absolute path inside ``folder_root`` (see LibraryClient). WebDAV gives no symlinks;
        mounts inside the folder are part of the folder by Nextcloud's own view."""
        return join_in_folder(folder_root, relative)

    def stat(self, path: str) -> LibraryStat:
        return self._propfind(path, 0)[0]

    def list(self, path: str, depth: int = 1) -> list[LibraryStat]:
        if depth not in (0, 1):
            raise ValueError("depth is 0 or 1 (Nextcloud refuses Depth: infinity)")
        p = check_path(path)
        items = self._propfind(p, depth)
        return [s for s in items if s.path != p] if depth == 1 else items

    def download(self, path: str) -> bytes:
        return self.download_with_etag(path)[0]

    def download_with_etag(self, path: str) -> tuple[bytes, str]:
        with self._http.stream("GET", self._url(path)) as r:
            if r.status_code >= 400:
                r.read()
                self._raise(r, path)
            chunks: list[bytes] = []
            total = 0
            for chunk in r.iter_bytes():
                total += len(chunk)
                if total > self.max_download:
                    raise DeskError(
                        _reason(
                            ReasonCode.file_too_large, "file too large", path=path, limit=self.max_download
                        )
                    )
                chunks.append(chunk)
            return b"".join(chunks), (r.headers.get("etag") or "").strip('"')

    def upload(
        self, path: str, data: bytes, if_match_etag: str | None, *, create_only: bool = False
    ) -> LibraryStat:
        """PUT the bytes. ``if_match_etag`` guards an overwrite; ``create_only`` refuses an existing file
        (If-None-Match: *). Raises LibraryConflict on a stale ETag or an existing file."""
        h = {"Content-Type": "application/octet-stream"}
        if if_match_etag:
            h["If-Match"] = f'"{if_match_etag}"'
        if create_only:
            h["If-None-Match"] = "*"
        if if_match_etag:
            # Nextcloud derives a file's ETag from its mtime in seconds: two writes in the same second
            # would keep the same ETag, and If-Match could not tell them apart. Each overwrite moves the
            # mtime forward.
            prev = self.stat(path).modified_at.timestamp()
            h["X-OC-Mtime"] = str(max(int(dt.datetime.now(dt.UTC).timestamp()), int(prev) + 1))
        r = self._http.put(self._url(path), content=data, headers=h)
        self._raise(r, path)
        st = self.stat(path)
        # the ETag the PUT answered with is the new version's; a PROPFIND straight after can lag behind
        put_etag = (r.headers.get("oc-etag") or r.headers.get("etag") or "").strip('"')
        return dataclasses.replace(st, etag=put_etag) if put_etag and put_etag != st.etag else st

    def mkdir(self, path: str) -> LibraryStat:
        r = self._http.request("MKCOL", self._url(path))
        self._raise(r, path)
        return self.stat(path)

    def move(self, path: str, to_path: str) -> LibraryStat:
        dest = self.base_url + self._url(to_path)
        r = self._http.request("MOVE", self._url(path), headers={"Destination": dest, "Overwrite": "F"})
        self._raise(r, path)
        return self.stat(to_path)

    def versions(self, path: str) -> list[LibraryVersion]:
        st = self.stat(path)
        url = f"/remote.php/dav/versions/{quote(self.user, safe='')}/versions/{st.nc_file_id}"
        r = self._http.request(
            "PROPFIND", url, headers={"Depth": "1", "Content-Type": "application/xml"}, content=_PROPFIND
        )
        if r.status_code == 404:
            return []
        self._raise(r, path)
        out: list[LibraryVersion] = []
        for resp in ET.fromstring(r.content).findall("d:response", _NS):
            href = resp.findtext("d:href", default="", namespaces=_NS).rstrip("/")
            name = href.rsplit("/", 1)[-1]
            if not name or name == str(st.nc_file_id):
                continue
            s = self._stat_of(resp)
            out.append(LibraryVersion(version=name, size=s.size, modified_at=s.modified_at))
        return out

    def download_version(self, path: str, version: str) -> bytes:
        if not version.isdigit():
            raise ValueError("version ids are digits")
        st = self.stat(path)
        r = self._http.get(
            f"/remote.php/dav/versions/{quote(self.user, safe='')}/versions/{st.nc_file_id}/{version}"
        )
        self._raise(r, path)
        return r.content

    def whoami(self) -> dict[str, object]:
        """OCS: the account's id, display name and quota (also a credential check)."""
        r = self._http.get("/ocs/v2.php/cloud/user", params={"format": "json"})
        self._raise(r, "/")
        data = r.json().get("ocs", {}).get("data", {})
        return {"id": data.get("id"), "display_name": data.get("display-name"), "quota": data.get("quota")}

    # PLAN NC1 lists these; the office tools do not need them yet, so a caller learns at once.
    def lock(self, path: str) -> None:
        raise NotImplementedError("NC1 lock: not in this slice")

    def unlock(self, path: str) -> None:
        raise NotImplementedError("NC1 unlock: not in this slice")

    def set_version_label(self, path: str, version: str, label: str) -> None:
        raise NotImplementedError("NC1 set_version_label: not in this slice")

    def notify(self, user: str, subject: str, message: str, link: str | None = None) -> None:
        raise NotImplementedError("NC1 notify: not in this slice")

    def tag(self, path: str, add: Sequence[str] = (), remove: Sequence[str] = ()) -> None:
        raise NotImplementedError("NC1 tag: not in this slice")

    def editing_sessions(self, path: str) -> int:
        return 0

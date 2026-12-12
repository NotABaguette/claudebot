"""S2 evidence store: content-addressed (SHA-256), write-once, verified on every read.

Two back-ends implement ``desk.interfaces.EvidenceStore``:

``FsEvidenceStore``
    A write-once tree on the ``desk-evidence`` volume::

        <root>/objects/<aa>/<bb>/<sha256>             the bytes, mode 0444
        <root>/objects/<aa>/<bb>/<sha256>.meta.json   sidecar: sha256, size, kind, stored_at
        <root>/tmp/                                   staging for atomic writes

    A put streams into ``tmp/`` while hashing, fsyncs, then publishes with ``os.link``, which fails
    when the name exists, so an object is never replaced. The sidecar is published the same way after
    the object; the first put's ``kind`` and time are kept. Directories are fsynced after each link.

``S3EvidenceStore``
    A versioned bucket (Ceph RGW or any S3) with optional Object Lock. Objects are written with
    ``If-None-Match: *`` (never replace), an ``x-amz-checksum-sha256`` the server checks, the
    metadata in user metadata (``kind``, ``stored-at``, ``sha256``) and, when configured, an Object
    Lock mode and retain-until date.

Common rules:

- The key of an object is its lowercase hex SHA-256 and nothing else. Every public method checks the
  hash with ``re.fullmatch`` before it builds a path or key, so no caller-supplied string reaches the
  file system or the bucket: traversal is impossible by construction.
- ``put`` copies the input once into a staging file while hashing, so the bytes stored are exactly the
  bytes hashed even if the source file changes during the call. ``expected_sha256`` (used by the copy
  tool and by callers that already know the hash) is checked before anything is published: a forged
  hash is refused.
- Reads verify the content against its name; a mismatch raises ``EvidenceIntegrityError`` and the
  bytes are never returned.
- There is no delete and no overwrite. Putting identical content again is a no-op that returns the
  same hash (after verifying the stored copy).
- ``copy_store`` moves a store from one back-end to another and verifies every hash on both sides.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import errno
import hashlib
import io
import json
import os
import re
import secrets
import stat as stat_mod
import sys
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, BinaryIO, Literal

from desk.interfaces import EvidenceIntegrityError, EvidenceStat
from desk.types import Reason, ReasonCode

CHUNK = 1024 * 1024
DEFAULT_MAX_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB; one workbook or a scanned document is far below
SPOOL_IN_MEMORY = 8 * 1024 * 1024

SHA256_RE = re.compile(r"[0-9a-f]{64}")
KIND_RE = re.compile(r"[a-z][a-z0-9_.-]{0,63}")

# Reason codes. ReasonCode has no evidence-specific code yet; an additive proposal
# (evidence_integrity_failed) is in office/contracts/CHANGES.md. Until it is accepted the store uses
# insufficient_evidence with params["check"] naming what failed, and file_too_large for the size limit.
_INTEGRITY_CODE = ReasonCode.insufficient_evidence
_TOO_LARGE_CODE = ReasonCode.file_too_large

Source = bytes | bytearray | memoryview | Path | BinaryIO


def _integrity_error(check: str, message: str, **params: str | int) -> EvidenceIntegrityError:
    return EvidenceIntegrityError(
        Reason(code=_INTEGRITY_CODE, message=message, params={"check": check, **params})
    )


def _too_large(limit: int) -> EvidenceIntegrityError:
    return EvidenceIntegrityError(
        Reason(
            code=_TOO_LARGE_CODE,
            message=f"evidence object exceeds the {limit} byte limit",
            params={"limit": limit},
        )
    )


def check_sha256(sha256: str) -> str:
    """Return ``sha256`` if it is 64 lowercase hex characters, else raise. The only gate for keys."""
    if not isinstance(sha256, str) or SHA256_RE.fullmatch(sha256) is None:
        raise _integrity_error("invalid_hash", "not a lowercase hex sha256")
    return sha256


def check_kind(kind: str) -> str:
    """Kinds are short slugs such as ``pre_image``, ``page_image``, ``audit_checkpoint``."""
    if not isinstance(kind, str) or KIND_RE.fullmatch(kind) is None:
        raise _integrity_error("invalid_kind", "evidence kind must match [a-z][a-z0-9_.-]{0,63}")
    return kind


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


@dataclass(slots=True)
class _Staged:
    """Input copied once into a staging file while hashing."""

    sha256: str
    size: int
    file: IO[bytes]

    def rewind(self) -> IO[bytes]:
        self.file.seek(0)
        return self.file

    def close(self) -> None:
        self.file.close()


def _iter_source(data: Source) -> Iterator[bytes]:
    if isinstance(data, bytes | bytearray | memoryview):
        view = memoryview(data)
        for i in range(0, len(view), CHUNK):
            yield bytes(view[i : i + CHUNK])
        return
    if isinstance(data, Path):
        with open(data, "rb") as fh:
            while chunk := fh.read(CHUNK):
                yield chunk
        return
    if hasattr(data, "read"):
        while chunk := data.read(CHUNK):
            yield chunk
        return
    raise TypeError(f"unsupported evidence source {type(data).__name__}")


def _stage(data: Source, max_bytes: int, target: IO[bytes]) -> _Staged:
    """Copy ``data`` into ``target`` while hashing; refuse more than ``max_bytes``."""
    digest = hashlib.sha256()
    size = 0
    for chunk in _iter_source(data):
        size += len(chunk)
        if size > max_bytes:
            raise _too_large(max_bytes)
        digest.update(chunk)
        target.write(chunk)
    target.flush()
    return _Staged(sha256=digest.hexdigest(), size=size, file=target)


def _check_expected(staged: _Staged, expected_sha256: str | None) -> None:
    if expected_sha256 is not None and staged.sha256 != expected_sha256:
        raise _integrity_error(
            "forged_hash",
            "content does not match the claimed sha256",
            claimed=expected_sha256,
            actual=staged.sha256,
        )


def _hash_stream(fh: IO[bytes]) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while chunk := fh.read(CHUNK):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


class _VerifyingReader(io.RawIOBase):
    """Wraps a stream already verified once; hashes again while it is read and raises at end of file
    if the bytes changed underneath (for example a replaced file between the check and the read)."""

    def __init__(self, inner: IO[bytes], sha256: str) -> None:
        self._inner = inner
        self._sha256 = sha256
        self._digest = hashlib.sha256()
        self._done = False

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        view = memoryview(buffer).cast("B")
        chunk = self._inner.read(len(view))
        if not chunk:
            if not self._done:
                self._done = True
                if self._digest.hexdigest() != self._sha256:
                    raise _integrity_error("content_mismatch", "evidence bytes changed while reading")
            return 0
        self._digest.update(chunk)
        view[: len(chunk)] = chunk
        return len(chunk)

    def close(self) -> None:
        try:
            self._inner.close()
        finally:
            super().close()


def _verifying(inner: IO[bytes], sha256: str) -> BinaryIO:
    return io.BufferedReader(_VerifyingReader(inner, sha256), buffer_size=CHUNK)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# File-system back-end
# ---------------------------------------------------------------------------


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class FsEvidenceStore:
    """Write-once evidence tree on a local or NFS volume."""

    DIR_MODE = 0o750
    FILE_MODE = 0o444

    def __init__(self, root: Path | str, *, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.root = Path(root)
        self.max_bytes = max_bytes
        self._objects = self.root / "objects"
        self._tmp = self.root / "tmp"
        self.root.mkdir(mode=self.DIR_MODE, exist_ok=True)  # may be a mount point or a link to one
        for d in (self._objects, self._tmp):
            d.mkdir(mode=self.DIR_MODE, exist_ok=True)
            if d.is_symlink() or not d.is_dir():
                raise _integrity_error("unsafe_root", f"{d} is not a plain directory")

    # -- paths ------------------------------------------------------------

    def _dir(self, sha256: str) -> Path:
        return self._objects / sha256[:2] / sha256[2:4]

    def _path(self, sha256: str) -> Path:
        return self._dir(check_sha256(sha256)) / sha256

    def _meta_path(self, sha256: str) -> Path:
        return self._dir(check_sha256(sha256)) / f"{sha256}.meta.json"

    def _ensure_dir(self, sha256: str) -> Path:
        d = self._dir(sha256)
        for p in (d.parent, d):
            try:
                p.mkdir(mode=self.DIR_MODE)
                _fsync_dir(p.parent)
            except FileExistsError:
                pass
            if p.is_symlink() or not p.is_dir():
                raise _integrity_error("unsafe_path", f"{p} is not a plain directory")
        return d

    def _open_object(self, sha256: str) -> IO[bytes]:
        path = self._path(sha256)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            raise
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise _integrity_error("unsafe_path", "evidence object is a symbolic link") from exc
            raise
        if not stat_mod.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise _integrity_error("unsafe_path", "evidence object is not a regular file")
        return os.fdopen(fd, "rb")

    # -- write --------------------------------------------------------------

    def _new_tmp(self) -> tuple[Path, IO[bytes]]:
        name = self._tmp / f"put-{secrets.token_hex(16)}"
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        return name, os.fdopen(fd, "wb")

    def put(self, data: Source, kind: str, *, expected_sha256: str | None = None) -> str:
        """Store ``data`` (bytes, a path or a binary stream) and return its sha256."""
        check_kind(kind)
        if expected_sha256 is not None:
            check_sha256(expected_sha256)
        tmp_path, fh = self._new_tmp()
        try:
            with fh:
                staged = _stage(data, self.max_bytes, fh)
                os.fsync(fh.fileno())
            _check_expected(staged, expected_sha256)
            os.chmod(tmp_path, self.FILE_MODE)
            sha = staged.sha256
            d = self._ensure_dir(sha)
            final = d / sha
            try:
                os.link(tmp_path, final)
                _fsync_dir(d)
            except FileExistsError:
                self._verify_existing(sha)
            self._publish_meta(sha, staged.size, kind)
            return sha
        finally:
            tmp_path.unlink(missing_ok=True)

    def _verify_existing(self, sha256: str) -> None:
        with self._open_object(sha256) as fh:
            actual, _ = _hash_stream(fh)
        if actual != sha256:
            raise _integrity_error(
                "overwrite_refused",
                "an object with this name exists with different bytes; it is kept and not replaced",
                actual=actual,
            )

    def _publish_meta(self, sha256: str, size: int, kind: str) -> None:
        meta_path = self._meta_path(sha256)
        if meta_path.exists():
            return
        body = json.dumps(
            {
                "schema_version": 1,
                "sha256": sha256,
                "size": size,
                "kind": kind,
                "stored_at": _now().isoformat(),
            },
            sort_keys=True,
        ).encode()
        tmp_path, fh = self._new_tmp()
        try:
            with fh:
                fh.write(body)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, self.FILE_MODE)
            try:
                os.link(tmp_path, meta_path)
                _fsync_dir(meta_path.parent)
            except FileExistsError:
                pass  # a concurrent put of the same content won; its metadata stands
        finally:
            tmp_path.unlink(missing_ok=True)

    # -- read ---------------------------------------------------------------

    def get(self, sha256: str) -> bytes:
        check_sha256(sha256)
        with self._open_object(sha256) as fh:
            data = fh.read(self.max_bytes + 1)
        if hashlib.sha256(data).hexdigest() != sha256:
            raise _integrity_error("content_mismatch", "stored bytes do not match their sha256")
        return data

    def open(self, sha256: str) -> BinaryIO:
        """A binary stream of the object, checked before it is returned and again at end of file."""
        check_sha256(sha256)
        fh = self._open_object(sha256)
        try:
            actual, _ = _hash_stream(fh)
            if actual != sha256:
                raise _integrity_error("content_mismatch", "stored bytes do not match their sha256")
            fh.seek(0)
        except BaseException:
            fh.close()
            raise
        return _verifying(fh, sha256)

    def exists(self, sha256: str) -> bool:
        return self._path(sha256).is_file()

    def stat(self, sha256: str) -> EvidenceStat:
        path = self._path(sha256)
        if not path.is_file():
            raise FileNotFoundError(sha256)
        size = path.stat().st_size
        try:
            meta = json.loads(self._meta_path(sha256).read_bytes())
        except FileNotFoundError as exc:
            raise _integrity_error("missing_metadata", "evidence sidecar is missing") from exc
        if meta.get("sha256") != sha256 or meta.get("size") != size:
            raise _integrity_error("metadata_mismatch", "sidecar does not describe this object")
        return EvidenceStat(
            sha256=sha256,
            size=size,
            kind=check_kind(meta["kind"]),
            stored_at=dt.datetime.fromisoformat(meta["stored_at"]),
        )

    def iter_hashes(self) -> Iterator[str]:
        """Every stored object's hash, in sorted order."""
        for a in sorted(self._objects.iterdir()):
            if not a.is_dir() or a.is_symlink():
                continue
            for b in sorted(a.iterdir()):
                if not b.is_dir() or b.is_symlink():
                    continue
                for f in sorted(b.iterdir()):
                    if SHA256_RE.fullmatch(f.name):
                        yield f.name


# ---------------------------------------------------------------------------
# S3 back-end
# ---------------------------------------------------------------------------

LockMode = Literal["GOVERNANCE", "COMPLIANCE"]


@dataclass(frozen=True, slots=True)
class S3Settings:
    """Configuration of an S3 evidence bucket. Credentials come from the usual boto3 sources
    (environment, instance profile, config file); none are kept here."""

    bucket: str
    prefix: str = ""
    endpoint_url: str | None = None
    region_name: str | None = None
    require_versioning: bool = True
    object_lock_mode: LockMode | None = None
    retention_days: int | None = None

    def __post_init__(self) -> None:
        if self.prefix and (
            self.prefix.startswith("/")
            or not self.prefix.endswith("/")
            or any(seg in {"", ".", ".."} for seg in self.prefix[:-1].split("/"))
        ):
            raise ValueError("prefix must be empty or like 'desk-evidence/' (no leading /, no . or ..)")
        if (self.object_lock_mode is None) != (self.retention_days is None):
            raise ValueError("object_lock_mode and retention_days are set together")
        if self.retention_days is not None and self.retention_days < 1:
            raise ValueError("retention_days must be at least 1")


class S3EvidenceStore:
    """Evidence in a versioned S3 bucket, optionally under Object Lock (Ceph RGW in production)."""

    def __init__(
        self,
        settings: S3Settings,
        *,
        client: Any | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
    ) -> None:
        self.settings = settings
        self.max_bytes = max_bytes
        if client is None:
            import boto3  # optional dependency: the "evidence" extra

            client = boto3.client("s3", endpoint_url=settings.endpoint_url, region_name=settings.region_name)
        self._s3 = client
        self._check_bucket()

    def _check_bucket(self) -> None:
        s = self.settings
        if s.require_versioning:
            status = self._s3.get_bucket_versioning(Bucket=s.bucket).get("Status")
            if status != "Enabled":
                raise _integrity_error(
                    "bucket_not_versioned", f"bucket {s.bucket} must have versioning enabled"
                )
        if s.object_lock_mode is not None:
            from botocore.exceptions import ClientError

            try:
                conf = self._s3.get_object_lock_configuration(Bucket=s.bucket)
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code")
                if code != "ObjectLockConfigurationNotFoundError":
                    raise
                conf = {}
            if conf.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled") != "Enabled":
                raise _integrity_error("bucket_without_object_lock", f"bucket {s.bucket} has no Object Lock")

    def _key(self, sha256: str) -> str:
        check_sha256(sha256)
        return f"{self.settings.prefix}objects/{sha256[:2]}/{sha256[2:4]}/{sha256}"

    @staticmethod
    def _is_missing(exc: Exception) -> bool:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        return code in {"404", "NoSuchKey", "NotFound"}

    @staticmethod
    def _is_precondition(exc: Exception) -> bool:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        return code in {"PreconditionFailed", "412", "ConditionalRequestConflict"}

    def _head(self, sha256: str) -> dict[str, Any] | None:
        from botocore.exceptions import ClientError

        try:
            return self._s3.head_object(
                Bucket=self.settings.bucket, Key=self._key(sha256), ChecksumMode="ENABLED"
            )
        except ClientError as exc:
            if self._is_missing(exc):
                return None
            raise

    def _check_head(self, sha256: str, head: dict[str, Any]) -> None:
        """An object already exists under this key: prove its content is ``sha256`` before treating it
        as the evidence. User metadata is never proof. A server-verified ``ChecksumSHA256`` equal to the
        expected value is (S3 and Ceph RGW check that header on upload); without one the content is
        downloaded and re-hashed. Any mismatch is refused and the object is left in place."""
        checksum = head.get("ChecksumSHA256")
        expected_checksum = base64.b64encode(bytes.fromhex(sha256)).decode()
        if checksum is not None and checksum != expected_checksum:
            raise _integrity_error(
                "overwrite_refused", "an object with this key exists with a different checksum"
            )
        if checksum is None:
            body = self._get_body(sha256)
            try:
                digest = hashlib.sha256()
                for chunk in iter(lambda: body.read(CHUNK), b""):
                    digest.update(chunk)
            finally:
                body.close()
            if digest.hexdigest() != sha256:
                raise _integrity_error(
                    "overwrite_refused",
                    "an object with this key exists with different bytes; it is kept and not replaced",
                    actual=digest.hexdigest(),
                )

    def put(self, data: Source, kind: str, *, expected_sha256: str | None = None) -> str:
        from botocore.exceptions import ClientError

        check_kind(kind)
        if expected_sha256 is not None:
            check_sha256(expected_sha256)
        s = self.settings
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_IN_MEMORY) as spool:
            staged = _stage(data, self.max_bytes, spool)  # type: ignore[arg-type]
            _check_expected(staged, expected_sha256)
            sha = staged.sha256
            head = self._head(sha)
            if head is not None:
                self._check_head(sha, head)
                return sha
            stored_at = _now()
            args: dict[str, Any] = {
                "Bucket": s.bucket,
                "Key": self._key(sha),
                "Body": staged.rewind(),
                "ContentLength": staged.size,
                "ContentType": "application/octet-stream",
                "ChecksumAlgorithm": "SHA256",
                "ChecksumSHA256": base64.b64encode(bytes.fromhex(sha)).decode(),
                "IfNoneMatch": "*",
                "Metadata": {
                    "sha256": sha,
                    "kind": kind,
                    "stored-at": stored_at.isoformat(),
                    "size": str(staged.size),
                },
            }
            if s.object_lock_mode is not None and s.retention_days is not None:
                args["ObjectLockMode"] = s.object_lock_mode
                args["ObjectLockRetainUntilDate"] = stored_at + dt.timedelta(days=s.retention_days)
            try:
                self._s3.put_object(**args)
            except ClientError as exc:
                if not self._is_precondition(exc):
                    raise
                head = self._head(sha)  # a concurrent put of the same content won
                if head is None:
                    raise
                self._check_head(sha, head)
            return sha

    def _get_body(self, sha256: str) -> Any:
        from botocore.exceptions import ClientError

        try:
            return self._s3.get_object(Bucket=self.settings.bucket, Key=self._key(sha256))["Body"]
        except ClientError as exc:
            if self._is_missing(exc):
                raise FileNotFoundError(sha256) from exc
            raise

    def _download_verified(self, sha256: str) -> IO[bytes]:
        body = self._get_body(sha256)
        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_IN_MEMORY)  # noqa: SIM115 - returned open
        try:
            digest = hashlib.sha256()
            size = 0
            for chunk in iter(lambda: body.read(CHUNK), b""):
                size += len(chunk)
                if size > self.max_bytes:
                    raise _too_large(self.max_bytes)
                digest.update(chunk)
                spool.write(chunk)
            if digest.hexdigest() != sha256:
                raise _integrity_error("content_mismatch", "stored bytes do not match their sha256")
            spool.seek(0)
            return spool  # type: ignore[return-value]
        except BaseException:
            spool.close()
            raise
        finally:
            body.close()

    def get(self, sha256: str) -> bytes:
        with self._download_verified(sha256) as fh:
            return fh.read()

    def open(self, sha256: str) -> BinaryIO:
        return _verifying(self._download_verified(sha256), sha256)

    def exists(self, sha256: str) -> bool:
        return self._head(sha256) is not None

    def stat(self, sha256: str) -> EvidenceStat:
        head = self._head(sha256)
        if head is None:
            raise FileNotFoundError(sha256)
        meta = head.get("Metadata", {})
        size = int(head["ContentLength"])
        if meta.get("sha256") != sha256 or meta.get("size") != str(size):
            raise _integrity_error("metadata_mismatch", "object metadata does not describe this object")
        return EvidenceStat(
            sha256=sha256,
            size=size,
            kind=check_kind(meta.get("kind", "")),
            stored_at=dt.datetime.fromisoformat(meta["stored-at"]),
        )

    def iter_hashes(self) -> Iterator[str]:
        prefix = f"{self.settings.prefix}objects/"
        paginator = self._s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.settings.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                name = item["Key"].rsplit("/", 1)[-1]
                if SHA256_RE.fullmatch(name) and item["Key"] == self._key(name):
                    yield name


# ---------------------------------------------------------------------------
# Copy tool
# ---------------------------------------------------------------------------

AnyStore = FsEvidenceStore | S3EvidenceStore


@dataclass(slots=True)
class CopyReport:
    copied: int = 0
    already_present: int = 0
    verified: int = 0
    failed: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failed


def copy_store(source: AnyStore, target: AnyStore, hashes: Iterable[str] | None = None) -> CopyReport:
    """Copy every object (or the given hashes) from ``source`` to ``target``, keeping each object's
    kind, then read each back from ``target`` and verify its hash. Objects that fail are listed in the
    report; the rest are copied. Nothing is deleted from either store."""
    report = CopyReport()
    for sha in hashes if hashes is not None else source.iter_hashes():
        try:
            check_sha256(sha)
            kind = source.stat(sha).kind
            if target.exists(sha):
                report.already_present += 1
            else:
                with source.open(sha) as fh:
                    target.put(fh, kind, expected_sha256=sha)
                report.copied += 1
            with target.open(sha) as fh:
                actual, _ = _hash_stream(fh)
            if actual != sha:
                raise _integrity_error("content_mismatch", "copy does not match its sha256")
            report.verified += 1
        except (EvidenceIntegrityError, FileNotFoundError) as exc:
            report.failed[sha] = str(exc) or type(exc).__name__
    return report


def _store_from_url(url: str) -> AnyStore:
    """``fs:/path/to/root`` or ``s3://bucket/prefix/`` (endpoint from ``DESK_EVIDENCE_S3_ENDPOINT``)."""
    if url.startswith("fs:"):
        return FsEvidenceStore(url[3:])
    if url.startswith("s3://"):
        bucket, _, prefix = url[5:].partition("/")
        return S3EvidenceStore(
            S3Settings(
                bucket=bucket,
                prefix=prefix,
                endpoint_url=os.environ.get("DESK_EVIDENCE_S3_ENDPOINT"),
                region_name=os.environ.get("DESK_EVIDENCE_S3_REGION"),
            )
        )
    raise ValueError(f"unknown store url {url!r}; use fs:/path or s3://bucket/prefix/")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m desk.store.evidence")
    sub = parser.add_subparsers(dest="cmd", required=True)
    cp = sub.add_parser("copy", help="copy a store to another back-end and verify every hash")
    cp.add_argument("source")
    cp.add_argument("target")
    vf = sub.add_parser("verify", help="read every object of a store and verify its hash")
    vf.add_argument("store")
    args = parser.parse_args(argv)
    if args.cmd == "copy":
        report = copy_store(_store_from_url(args.source), _store_from_url(args.target))
    else:
        store = _store_from_url(args.store)
        report = CopyReport()
        for sha in store.iter_hashes():
            try:
                with store.open(sha) as fh:
                    _hash_stream(fh)
                report.verified += 1
            except EvidenceIntegrityError as exc:
                report.failed[sha] = str(exc)
    print(
        json.dumps(
            {
                "copied": report.copied,
                "already_present": report.already_present,
                "verified": report.verified,
                "failed": report.failed,
            },
            indent=2,
        )
    )
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())

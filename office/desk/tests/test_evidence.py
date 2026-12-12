"""S2 evidence store: one suite for both back-ends (file system, and S3 against moto)."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import io
import json
import os
import stat
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from desk.interfaces import EvidenceIntegrityError, EvidenceStore
from desk.store.evidence import (
    CopyReport,
    FsEvidenceStore,
    S3EvidenceStore,
    S3Settings,
    copy_store,
    main,
)
from desk.types import ReasonCode

boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")

PERSIAN = "فاکتور شماره ۱۲۳۴ — مبلغ ٥٠٠٠ درهم".encode()
BUCKET = "desk-evidence-test"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    for k, v in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "us-east-1",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET, ObjectLockEnabledForBucket=True)  # implies versioning
        yield client


def make_s3(client: Any, **kw: Any) -> S3EvidenceStore:
    return S3EvidenceStore(S3Settings(bucket=BUCKET, prefix="desk/", **kw), client=client)


@pytest.fixture(params=["fs", "s3"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Any]:
    if request.param == "fs":
        yield FsEvidenceStore(tmp_path / "evidence")
    else:
        yield make_s3(request.getfixturevalue("aws"))


def corrupt(store: Any, digest: str, new: bytes) -> None:
    """Change the stored bytes behind the store's back (an attacker or a bad disk)."""
    if isinstance(store, FsEvidenceStore):
        path = store._path(digest)
        os.chmod(path, 0o644)
        path.write_bytes(new)
    else:
        store._s3.put_object(
            Bucket=BUCKET,
            Key=store._key(digest),
            Body=new,
            Metadata={"sha256": digest, "kind": "pre_image", "stored-at": "2026-01-01T00:00:00+00:00"},
        )


# -- the shared suite ----------------------------------------------------------


def test_conforms_to_the_frozen_protocol(store: Any) -> None:
    assert isinstance(store, EvidenceStore)


def test_put_returns_sha256_and_get_returns_the_bytes(store: Any) -> None:
    digest = store.put(PERSIAN, "page_image")
    assert digest == sha(PERSIAN)
    assert store.get(digest) == PERSIAN
    assert store.exists(digest)
    with store.open(digest) as fh:
        assert fh.read() == PERSIAN


def test_put_accepts_path_and_stream(store: Any, tmp_path: Path) -> None:
    src = tmp_path / "خرید.xlsx"
    src.write_bytes(b"PK\x03\x04 workbook bytes")
    assert store.put(src, "pre_image") == sha(src.read_bytes())
    assert store.put(io.BytesIO(b"stream"), "crop") == sha(b"stream")


def test_empty_object(store: Any) -> None:
    digest = store.put(b"", "crop")
    assert digest == sha(b"")
    assert store.get(digest) == b""


def test_identical_content_is_stored_once(store: Any) -> None:
    a = store.put(PERSIAN, "page_image")
    b = store.put(PERSIAN, "crop")  # a second kind does not replace the first
    assert a == b
    assert store.stat(a).kind == "page_image"
    assert list(store.iter_hashes()) == [a]
    if isinstance(store, S3EvidenceStore):
        versions = store._s3.list_object_versions(Bucket=BUCKET, Prefix=store._key(a))
        assert len(versions.get("Versions", [])) == 1


def test_forged_hash_is_refused_and_nothing_is_stored(store: Any) -> None:
    forged = sha(b"something else")
    with pytest.raises(EvidenceIntegrityError) as exc:
        store.put(PERSIAN, "pre_image", expected_sha256=forged)
    assert exc.value.reason.params["check"] == "forged_hash"
    assert not store.exists(forged)
    assert not store.exists(sha(PERSIAN))


def test_correct_expected_hash_is_accepted(store: Any) -> None:
    assert store.put(PERSIAN, "pre_image", expected_sha256=sha(PERSIAN)) == sha(PERSIAN)


@pytest.mark.parametrize("reader", ["get", "open"])
def test_corrupted_bytes_are_never_returned(store: Any, reader: str) -> None:
    digest = store.put(PERSIAN, "pre_image")
    corrupt(store, digest, PERSIAN[:-1] + b"X")
    with pytest.raises(EvidenceIntegrityError) as exc:
        if reader == "get":
            store.get(digest)
        else:
            store.open(digest).read()
    assert exc.value.reason.code == ReasonCode.insufficient_evidence
    assert exc.value.reason.params["check"] == "content_mismatch"


def test_truncated_object_is_detected(store: Any) -> None:
    digest = store.put(b"x" * 5000, "pre_image")
    corrupt(store, digest, b"x" * 4999)
    with pytest.raises(EvidenceIntegrityError):
        store.get(digest)


BAD_KEYS = [
    "../../etc/passwd",
    "../" + "a" * 61,
    "/" + "a" * 63,
    "a" * 63,
    "a" * 65,
    "A" * 64,  # uppercase is not the canonical form
    "a" * 63 + "\n",
    "a" * 32 + "/" + "a" * 31,
    "a" * 32 + "\\" + "a" * 31,
    "a" * 63 + "\x00",
    "ا" * 64,
    "",
]


@pytest.mark.parametrize("key", BAD_KEYS)
@pytest.mark.parametrize("method", ["get", "open", "exists", "stat"])
def test_keys_are_traversal_proof(store: Any, key: str, method: str) -> None:
    with pytest.raises(EvidenceIntegrityError) as exc:
        getattr(store, method)(key)
    assert exc.value.reason.params["check"] == "invalid_hash"


@pytest.mark.parametrize("key", ["../x", "A" * 64, "a" * 63])
def test_expected_hash_must_be_canonical(store: Any, key: str) -> None:
    with pytest.raises(EvidenceIntegrityError):
        store.put(b"data", "crop", expected_sha256=key)


@pytest.mark.parametrize("kind", ["", "Pre_Image", "../x", "a/b", "x" * 65, "تصویر", "1abc"])
def test_kind_must_be_a_slug(store: Any, kind: str) -> None:
    with pytest.raises(EvidenceIntegrityError):
        store.put(b"data", kind)


def test_missing_object(store: Any) -> None:
    missing = sha(b"never stored")
    assert not store.exists(missing)
    with pytest.raises(FileNotFoundError):
        store.get(missing)
    with pytest.raises(FileNotFoundError):
        store.stat(missing)


def test_stat_describes_the_object(store: Any) -> None:
    before = dt.datetime.now(dt.UTC).replace(microsecond=0)
    digest = store.put(PERSIAN, "page_image")
    st = store.stat(digest)
    assert st.sha256 == digest
    assert st.size == len(PERSIAN)
    assert st.kind == "page_image"
    assert st.stored_at.tzinfo is not None
    assert before <= st.stored_at <= dt.datetime.now(dt.UTC)


def test_size_limit(store: Any, tmp_path: Path) -> None:
    store.max_bytes = 10
    with pytest.raises(EvidenceIntegrityError) as exc:
        store.put(b"x" * 11, "crop")
    assert exc.value.reason.code == ReasonCode.file_too_large
    assert not store.exists(sha(b"x" * 11))
    assert store.put(b"x" * 10, "crop") == sha(b"x" * 10)
    if isinstance(store, FsEvidenceStore):
        assert list((store.root / "tmp").iterdir()) == []


def test_large_file_streams(store: Any, tmp_path: Path) -> None:
    big = tmp_path / "big.bin"
    block = os.urandom(1024 * 1024)
    with big.open("wb") as fh:
        for _ in range(12):
            fh.write(block)
    expected = sha(block * 12)
    digest = store.put(big, "pre_image")
    assert digest == expected
    h = hashlib.sha256()
    with store.open(digest) as fh:
        while chunk := fh.read(256 * 1024):
            h.update(chunk)
    assert h.hexdigest() == expected
    assert store.stat(digest).size == 12 * 1024 * 1024


def test_there_is_no_delete_or_overwrite_method(store: Any) -> None:
    for name in ("delete", "remove", "unlink", "overwrite", "replace"):
        assert not hasattr(store, name)


def test_concurrent_puts_of_the_same_content(store: Any) -> None:
    errors: list[BaseException] = []
    results: list[str] = []

    def worker() -> None:
        try:
            results.append(store.put(PERSIAN, "page_image"))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert set(results) == {sha(PERSIAN)}
    assert list(store.iter_hashes()) == [sha(PERSIAN)]
    assert store.get(sha(PERSIAN)) == PERSIAN


def test_overwrite_with_different_bytes_is_refused(store: Any) -> None:
    """A name that already holds other bytes (planted or rotted) is never replaced by a put."""
    digest = sha(PERSIAN)
    if isinstance(store, FsEvidenceStore):
        d = store._ensure_dir(digest)
        (d / digest).write_bytes(b"planted")
    else:
        store._s3.put_object(
            Bucket=BUCKET, Key=store._key(digest), Body=b"planted", Metadata={"sha256": sha(b"planted")}
        )
    with pytest.raises(EvidenceIntegrityError) as exc:
        store.put(PERSIAN, "pre_image")
    assert exc.value.reason.params["check"] == "overwrite_refused"
    with pytest.raises(EvidenceIntegrityError):
        store.get(digest)


# -- file-system specifics -------------------------------------------------------


def test_fs_layout_and_permissions(tmp_path: Path) -> None:
    store = FsEvidenceStore(tmp_path / "ev")
    digest = store.put(PERSIAN, "pre_image")
    path = tmp_path / "ev" / "objects" / digest[:2] / digest[2:4] / digest
    assert path.read_bytes() == PERSIAN
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode & 0o222 == 0, oct(mode)
    meta = path.with_name(f"{digest}.meta.json")
    assert stat.S_IMODE(meta.stat().st_mode) & 0o222 == 0
    assert list((tmp_path / "ev" / "tmp").iterdir()) == []


def test_fs_refuses_a_symlinked_object(tmp_path: Path) -> None:
    store = FsEvidenceStore(tmp_path / "ev")
    outside = tmp_path / "outside"
    outside.write_bytes(PERSIAN)
    digest = sha(PERSIAN)
    d = store._ensure_dir(digest)
    (d / digest).symlink_to(outside)
    with pytest.raises(EvidenceIntegrityError) as exc:
        store.get(digest)
    assert exc.value.reason.params["check"] == "unsafe_path"


def test_fs_refuses_a_symlinked_root(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    (real / "objects").mkdir()
    (real / "tmp").mkdir()
    store = FsEvidenceStore(tmp_path / "link")  # the root itself may be a mount point or link
    assert store.put(b"x", "crop") == sha(b"x")
    (real / "objects").rename(real / "objects-real")
    (real / "objects").symlink_to(real / "objects-real")
    with pytest.raises(EvidenceIntegrityError):
        FsEvidenceStore(tmp_path / "link")


def test_fs_sidecar_tamper_is_detected(tmp_path: Path) -> None:
    store = FsEvidenceStore(tmp_path / "ev")
    digest = store.put(PERSIAN, "pre_image")
    meta = store._meta_path(digest)
    os.chmod(meta, 0o644)
    fake = {"sha256": digest, "size": 1, "kind": "crop", "stored_at": "2026-01-01T00:00:00+00:00"}
    meta.write_text(json.dumps(fake))
    with pytest.raises(EvidenceIntegrityError) as exc:
        store.stat(digest)
    assert exc.value.reason.params["check"] == "metadata_mismatch"


def test_fs_source_changing_during_put_cannot_desync_hash(tmp_path: Path) -> None:
    """The hash returned is always the hash of the bytes stored."""

    class Flaky(io.RawIOBase):
        def __init__(self) -> None:
            self.parts = [b"first ", b"second"]

        def readable(self) -> bool:
            return True

        def read(self, n: int = -1) -> bytes:
            return self.parts.pop(0) if self.parts else b""

    store = FsEvidenceStore(tmp_path / "ev")
    digest = store.put(Flaky(), "crop")  # type: ignore[arg-type]
    assert store.get(digest) == b"first second"
    assert digest == sha(b"first second")


# -- S3 specifics ------------------------------------------------------------------


def test_s3_writes_object_lock_and_checksum(aws: Any) -> None:
    store = make_s3(aws, object_lock_mode="COMPLIANCE", retention_days=30)
    digest = store.put(PERSIAN, "pre_image")
    head = aws.head_object(
        Bucket=BUCKET, Key=f"desk/objects/{digest[:2]}/{digest[2:4]}/{digest}", ChecksumMode="ENABLED"
    )
    assert head["ObjectLockMode"] == "COMPLIANCE"
    retain = head["ObjectLockRetainUntilDate"]
    assert dt.timedelta(days=29) < retain - dt.datetime.now(dt.UTC) <= dt.timedelta(days=30)
    assert head["Metadata"]["kind"] == "pre_image"
    assert head["Metadata"]["sha256"] == digest
    assert head["ChecksumSHA256"]


def test_s3_refuses_an_unversioned_bucket(aws: Any) -> None:
    aws.create_bucket(Bucket="plain-bucket")
    with pytest.raises(EvidenceIntegrityError) as exc:
        S3EvidenceStore(S3Settings(bucket="plain-bucket"), client=aws)
    assert exc.value.reason.params["check"] == "bucket_not_versioned"
    S3EvidenceStore(S3Settings(bucket="plain-bucket", require_versioning=False), client=aws)


def test_s3_refuses_object_lock_settings_without_object_lock(aws: Any) -> None:
    aws.create_bucket(Bucket="versioned-only")
    aws.put_bucket_versioning(Bucket="versioned-only", VersioningConfiguration={"Status": "Enabled"})
    with pytest.raises(EvidenceIntegrityError) as exc:
        S3EvidenceStore(
            S3Settings(bucket="versioned-only", object_lock_mode="GOVERNANCE", retention_days=1), client=aws
        )
    assert exc.value.reason.params["check"] == "bucket_without_object_lock"


def _plant(aws: Any, store: S3EvidenceStore, digest: str, body: bytes, checksum_of: bytes | None) -> None:
    args: dict[str, Any] = {
        "Bucket": BUCKET,
        "Key": store._key(digest),
        "Body": body,
        # metadata claims the right hash: it must never be taken as proof
        "Metadata": {"sha256": digest, "kind": "pre_image", "size": str(len(body))},
    }
    if checksum_of is not None:
        args["ChecksumAlgorithm"] = "SHA256"
        args["ChecksumSHA256"] = base64.b64encode(hashlib.sha256(checksum_of).digest()).decode()
    aws.put_object(**args)


def test_s3_existing_object_with_right_metadata_but_wrong_bytes_is_refused(aws: Any) -> None:
    store = make_s3(aws)
    digest = sha(PERSIAN)
    _plant(aws, store, digest, b"forged bytes", checksum_of=None)
    with pytest.raises(EvidenceIntegrityError) as exc:
        store.put(PERSIAN, "pre_image")
    assert exc.value.reason.params["check"] == "overwrite_refused"


def test_s3_existing_object_with_a_different_checksum_is_refused(aws: Any) -> None:
    store = make_s3(aws)
    digest = sha(PERSIAN)
    _plant(aws, store, digest, b"forged bytes", checksum_of=b"forged bytes")
    with pytest.raises(EvidenceIntegrityError) as exc:
        store.put(PERSIAN, "pre_image")
    assert exc.value.reason.params["check"] == "overwrite_refused"


def test_s3_existing_object_without_checksum_is_verified_by_rehash(aws: Any) -> None:
    store = make_s3(aws)
    digest = sha(PERSIAN)
    _plant(aws, store, digest, PERSIAN, checksum_of=None)
    calls: list[str] = []
    real_get = store._get_body

    def spy(d: str) -> Any:
        calls.append(d)
        return real_get(d)

    store._get_body = spy  # type: ignore[method-assign]
    assert store.put(PERSIAN, "pre_image") == digest
    assert calls == [digest]  # accepted only after downloading and re-hashing


@pytest.mark.parametrize("planted", [PERSIAN, b"forged bytes"])
def test_s3_lost_race_path_also_verifies_content(aws: Any, planted: bytes) -> None:
    """If-None-Match fails because another writer got there first: same proof as the HEAD path."""
    store = make_s3(aws)
    digest = sha(PERSIAN)
    _plant(aws, store, digest, planted, checksum_of=None)
    real_head = store._head
    first = [True]

    def head_once_missing(d: str) -> Any:
        if first[0]:
            first[0] = False
            return None  # the object appears between our HEAD and our PUT
        return real_head(d)

    store._head = head_once_missing  # type: ignore[method-assign]
    if planted == PERSIAN:
        assert store.put(PERSIAN, "pre_image") == digest
    else:
        with pytest.raises(EvidenceIntegrityError) as exc:
            store.put(PERSIAN, "pre_image")
        assert exc.value.reason.params["check"] == "overwrite_refused"


@pytest.mark.parametrize("prefix", ["/abs/", "no-slash", "../up/", "a//b/", "./x/"])
def test_s3_prefix_is_validated(prefix: str) -> None:
    with pytest.raises(ValueError):
        S3Settings(bucket=BUCKET, prefix=prefix)


def test_s3_lock_settings_go_together() -> None:
    with pytest.raises(ValueError):
        S3Settings(bucket=BUCKET, object_lock_mode="GOVERNANCE")
    with pytest.raises(ValueError):
        S3Settings(bucket=BUCKET, retention_days=3)


def test_s3_ignores_foreign_keys_when_listing(aws: Any) -> None:
    store = make_s3(aws)
    digest = store.put(b"x", "crop")
    aws.put_object(Bucket=BUCKET, Key="desk/objects/zz/zz/not-a-hash", Body=b"y")
    aws.put_object(Bucket=BUCKET, Key=f"desk/objects/00/00/{digest}", Body=b"x")  # wrong fan-out
    assert list(store.iter_hashes()) == [digest]


# -- copy tool ----------------------------------------------------------------------


def _fill(store: Any) -> dict[str, bytes]:
    items = {b"one": "pre_image", PERSIAN: "page_image", b"\x00" * 3000: "crop"}
    return {store.put(data, kind): data for data, kind in items.items()}


def test_copy_fs_to_s3_and_back_verifies_every_hash(tmp_path: Path, aws: Any) -> None:
    fs = FsEvidenceStore(tmp_path / "ev")
    objects = _fill(fs)
    s3 = make_s3(aws)
    report = copy_store(fs, s3)
    assert report.ok
    assert (report.copied, report.verified) == (3, 3)
    for digest, data in objects.items():
        assert s3.get(digest) == data
        assert s3.stat(digest).kind == fs.stat(digest).kind
    # rerun is idempotent
    again = copy_store(fs, s3)
    assert (again.copied, again.already_present, again.verified) == (0, 3, 3)
    back = FsEvidenceStore(tmp_path / "back")
    assert copy_store(s3, back).verified == 3
    assert sorted(back.iter_hashes()) == sorted(objects)


def test_copy_reports_corrupt_source_objects_and_copies_the_rest(tmp_path: Path) -> None:
    src = FsEvidenceStore(tmp_path / "src")
    objects = _fill(src)
    bad = sha(b"one")
    corrupt(src, bad, b"two")
    dst = FsEvidenceStore(tmp_path / "dst")
    report = copy_store(src, dst)
    assert not report.ok
    assert set(report.failed) == {bad}
    assert report.copied == 2
    assert not dst.exists(bad)
    assert set(dst.iter_hashes()) == set(objects) - {bad}


def test_copy_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = FsEvidenceStore(tmp_path / "src")
    _fill(src)
    assert main(["copy", f"fs:{tmp_path / 'src'}", f"fs:{tmp_path / 'dst'}"]) == 0
    assert '"copied": 3' in capsys.readouterr().out
    assert main(["verify", f"fs:{tmp_path / 'dst'}"]) == 0
    corrupt(FsEvidenceStore(tmp_path / "dst"), sha(b"one"), b"rot")
    assert main(["verify", f"fs:{tmp_path / 'dst'}"]) == 1


def test_copy_report_default_is_ok() -> None:
    assert CopyReport().ok


# -- infra only -----------------------------------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("DESK_EVIDENCE_S3_REAL_BUCKET"),
    reason="infra-only: needs a real Object Lock bucket (Ceph RGW); set DESK_EVIDENCE_S3_REAL_BUCKET "
    "and DESK_EVIDENCE_S3_ENDPOINT. moto records lock headers but does not enforce retention.",
)
def test_real_object_lock_refuses_deleting_a_locked_version() -> None:  # pragma: no cover - infra
    from botocore.exceptions import ClientError

    bucket = os.environ["DESK_EVIDENCE_S3_REAL_BUCKET"]
    client = boto3.client("s3", endpoint_url=os.environ.get("DESK_EVIDENCE_S3_ENDPOINT"))
    store = S3EvidenceStore(
        S3Settings(bucket=bucket, prefix="lock-test/", object_lock_mode="COMPLIANCE", retention_days=1),
        client=client,
    )
    digest = store.put(f"lock test {uuid.uuid4()}".encode(), "crop")
    key = store._key(digest)
    version = client.head_object(Bucket=bucket, Key=key)["VersionId"]
    with pytest.raises(ClientError):
        client.delete_object(Bucket=bucket, Key=key, VersionId=version)
    assert store.exists(digest)

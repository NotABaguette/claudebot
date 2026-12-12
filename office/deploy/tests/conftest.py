"""Shared helpers: paths, and a small synthetic bundle built the way Build-Bundle.ps1 lays one out."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1]
BUNDLE_DIR = DEPLOY / "bundle"
SCHEMA_PATH = BUNDLE_DIR / "manifest.schema.json"
sys.path.insert(0, str(BUNDLE_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

NAMESPACE = "forge-office-bundle"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_manifest(bundle: Path, manifest: dict) -> None:
    (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def sign(bundle: Path, key: Path) -> None:
    sig = bundle / "manifest.json.sig"
    if sig.exists():
        sig.unlink()
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", NAMESPACE, str(bundle / "manifest.json")],
                   check=True, capture_output=True)


def relist(bundle: Path, manifest: dict) -> None:
    """Recompute files[] from what is on disk (what Build-Bundle does)."""
    files = []
    for p in sorted(bundle.rglob("*")):
        rel = p.relative_to(bundle).as_posix()
        if p.is_file() and rel not in ("manifest.json", "manifest.json.sig"):
            data = p.read_bytes()
            files.append({"path": rel, "size": len(data), "sha256": sha(data)})
    manifest["files"] = sorted(files, key=lambda f: f["path"])


@pytest.fixture(scope="session")
def keypair(tmp_path_factory) -> tuple[Path, Path, str]:
    if not shutil.which("ssh-keygen"):
        pytest.skip("ssh-keygen not available")
    d = tmp_path_factory.mktemp("key")
    key = d / "signing"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(key)], check=True)
    pub = (d / "signing.pub").read_text().strip()
    fp = subprocess.run(["ssh-keygen", "-l", "-E", "sha256", "-f", str(key)], capture_output=True, text=True,
                        check=True).stdout.split()[1]
    allowed = d / "allowed_signers"
    allowed.write_text(f'forge-office-test namespaces="{NAMESPACE}" {pub}\n')
    return key, allowed, fp


@pytest.fixture
def bundle(tmp_path, keypair) -> tuple[Path, dict]:
    """A signed two-image bundle: forge-server in three parts of 1000 bytes max, desk in one."""
    key, _, fp = keypair
    b = tmp_path / "forge-office-0.1.0"
    (b / "images").mkdir(parents=True)
    (b / "bin").mkdir()
    (b / "compose.yaml").write_text("name: forge-office\n")
    (b / "RUNBOOK.md").write_text("# runbook\n")
    (b / "CHANGELOG.md").write_text("# changes\n")
    (b / "bin" / "README.txt").write_text("U2 not built\n")
    images = []
    for name, size in (("forge-server", 2500), ("forge-office-desk", 700)):
        tar = bytes((i * 7 + len(name)) % 256 for i in range(size))
        parts = []
        for n, off in enumerate(range(0, size, 1000)):
            rel = f"images/{name}.tar.part{n:03d}"
            (b / rel).write_bytes(tar[off:off + 1000])
            parts.append(rel)
        images.append({"name": name, "ref": f"{name}:0.1.0", "id": "sha256:" + sha(name.encode()),
                       "size": size, "sha256": sha(tar), "parts": parts})
    manifest = {
        "schema": "forge-office-bundle/1",
        "version": "0.1.0",
        "commit": "0" * 40,
        "built_at": "2026-12-12T10:00:00Z",
        "target": {"os": "ubuntu-24.04", "arch": "amd64"},
        "signing": {"status": "unsigned-test", "namespace": NAMESPACE, "principal": "forge-office-test",
                    "key_fingerprint": fp},
        "images": images,
        "files": [],
        "migrations": {"alembic_head": "0006_one_package", "forge_head": "0015_team_budget"},
        "disk": {"bundle_bytes": 0, "images_bytes": 3200, "required_bytes": 10000},
        "update_from": {"min_version": "0.1.0"},
        "components": {"libreoffice": "4:25.2.3-2"},
    }
    relist(b, manifest)
    manifest["disk"]["bundle_bytes"] = sum(f["size"] for f in manifest["files"])
    write_manifest(b, manifest)
    sign(b, key)
    return b, manifest

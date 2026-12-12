"""verify_bundle.py: a good bundle verifies; any changed byte, extra or missing file, or bad signature does not."""

from __future__ import annotations

import json

import verify_bundle as vb
from conftest import SCHEMA_PATH, relist, sign, write_manifest


def run(bundle, allowed=None, **kw):
    return vb.verify(bundle, SCHEMA_PATH, allowed, kw.pop("principal", None), kw.pop("require_release", False),
                     kw.pop("skip_signature", allowed is None))


def test_good_bundle_verifies(bundle, keypair):
    b, _ = bundle
    r = run(b, keypair[1])
    assert r["ok"], r["errors"]
    assert r["checked"]["signature"] is True
    assert r["checked"]["images"] == 2


def test_cli_exit_codes(bundle, keypair, capsys):
    b, _ = bundle
    assert vb.main([str(b), "--allowed-signers", str(keypair[1])]) == 0
    assert "OK" in capsys.readouterr().out
    assert vb.main([str(b)]) == 2  # neither the pinned key nor --skip-signature
    assert vb.main([str(b / "nope"), "--skip-signature"]) == 2


def test_one_changed_byte_in_a_part_is_caught(bundle, keypair):
    b, _ = bundle
    part = b / "images" / "forge-server.tar.part001"
    data = bytearray(part.read_bytes())
    data[500] ^= 0x01
    part.write_bytes(bytes(data))
    r = run(b, keypair[1])
    assert not r["ok"]
    assert any("forge-server.tar.part001: SHA-256 mismatch" in e for e in r["errors"])
    assert any("image forge-server" in e for e in r["errors"])


def test_one_changed_byte_in_the_manifest_breaks_the_signature(bundle, keypair):
    b, _ = bundle
    raw = (b / "manifest.json").read_bytes().replace(b'"0.1.0"', b'"0.1.1"', 1)
    (b / "manifest.json").write_bytes(raw)
    r = run(b, keypair[1])
    assert not r["ok"]
    assert any(e.startswith("signature does not verify") for e in r["errors"])


def test_resigned_manifest_hiding_a_change_needs_the_pinned_key(bundle, keypair, tmp_path):
    """An attacker who edits a file and re-lists it must re-sign; their own key is not the pinned one."""
    import subprocess

    b, manifest = bundle
    (b / "compose.yaml").write_text("name: evil\n")
    relist(b, manifest)
    write_manifest(b, manifest)
    other = tmp_path / "other"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(other)], check=True)
    sign(b, other)
    r = run(b, keypair[1])
    assert not r["ok"]
    assert any(e.startswith("signature does not verify") for e in r["errors"])


def test_signature_from_the_right_key_in_the_wrong_namespace_fails(bundle, keypair):
    import subprocess

    b, _ = bundle
    (b / "manifest.json.sig").unlink()
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(keypair[0]), "-n", "file", str(b / "manifest.json")],
                   check=True, capture_output=True)
    assert not run(b, keypair[1])["ok"]


def test_missing_signature(bundle, keypair):
    b, _ = bundle
    (b / "manifest.json.sig").unlink()
    r = run(b, keypair[1])
    assert "manifest.json.sig: missing" in r["errors"]


def test_allowed_signers_from_inside_the_bundle_is_refused(bundle, keypair):
    b, _ = bundle
    inside = b / "allowed_signers"
    inside.write_text(keypair[1].read_text())
    r = run(b, inside)
    assert any("must not come from inside the bundle" in e for e in r["errors"])


def test_unlisted_and_missing_files(bundle, keypair):
    b, _ = bundle
    (b / "bin" / "extra.sh").write_text("echo hi\n")
    (b / "RUNBOOK.md").unlink()
    r = run(b, keypair[1])
    assert "bin/extra.sh: present but not in the manifest" in r["errors"]
    assert any(e.startswith("RUNBOOK.md: missing") for e in r["errors"])


def test_size_change_is_reported(bundle):
    b, _ = bundle
    (b / "CHANGELOG.md").write_text("# changes, longer\n")
    r = run(b)
    assert any(e.startswith("CHANGELOG.md: size") for e in r["errors"])


def test_require_release_refuses_a_test_bundle(bundle, keypair):
    b, _ = bundle
    r = run(b, keypair[1], require_release=True)
    assert not r["ok"]
    assert any("not a release bundle" in e for e in r["errors"])


def test_path_traversal_is_rejected_by_the_schema(bundle):
    b, manifest = bundle
    manifest["files"].append({"path": "../outside", "size": 1, "sha256": "0" * 64})
    write_manifest(b, manifest)
    r = run(b)
    assert not r["ok"]
    assert any(e.startswith("schema:") and "files" in e for e in r["errors"])


def test_image_tag_must_be_the_bundle_version(bundle):
    b, manifest = bundle
    manifest["images"][0]["ref"] = "forge-server:0.0.9"
    write_manifest(b, manifest)
    assert any("is not the bundle version" in e for e in run(b)["errors"])


def test_whole_image_hash_is_checked(bundle):
    b, manifest = bundle
    manifest["images"][1]["sha256"] = "f" * 64
    write_manifest(b, manifest)
    assert any("SHA-256 of the whole tar" in e for e in run(b)["errors"])


def test_json_report(bundle, keypair, capsys):
    b, _ = bundle
    assert vb.main([str(b), "--allowed-signers", str(keypair[1]), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["signing_status"] == "unsigned-test"

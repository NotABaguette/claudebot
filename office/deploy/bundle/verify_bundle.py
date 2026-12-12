#!/usr/bin/env python3
"""Verify a Forge Office offline bundle (PLAN.md R4.6, U1). Standard library only, Python 3.9+.

    verify_bundle.py BUNDLE_DIR --allowed-signers FILE [--principal NAME] [--require-release] [--json]
    verify_bundle.py BUNDLE_DIR --skip-signature ...     (checksums and schema only; tests and diagnostics)

Checks, in order, and reports every failure it finds rather than stopping at the first:
  1. manifest.json parses and matches manifest.schema.json (next to this script, or --schema);
  2. manifest.json.sig verifies with `ssh-keygen -Y verify` against the pinned allowed-signers file, in the
     namespace forge-office-bundle; with --require-release the manifest must also say signing.status=release;
  3. every listed file exists inside the bundle with the listed size and SHA-256, and no other file is present
     (only manifest.json and manifest.json.sig are unlisted);
  4. every image's parts are listed files, and their concatenation has the image's size and SHA-256.

The allowed-signers file is the trust anchor and must come from outside the bundle (the server pins it at first
install; the Windows script keeps its own copy). Exit status: 0 verified, 1 not verified, 2 usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

NAMESPACE = "forge-office-bundle"
UNLISTED = {"manifest.json", "manifest.json.sig"}
CHUNK = 4 * 1024 * 1024
SUPPORTED_KEYWORDS = {
    "$schema", "$id", "$defs", "$ref", "title", "description", "type", "required", "properties",
    "additionalProperties", "items", "enum", "const", "pattern", "minimum", "minLength", "minItems",
}


# ---------------------------------------------------------------- schema (the subset the manifest schema uses)

def _type_ok(value: Any, t: str) -> bool:
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "null":
        return value is None
    raise ValueError(f"unsupported type {t!r}")


def validate(value: Any, schema: dict, root: dict | None = None, where: str = "$") -> list[str]:
    """Validate against the keyword subset in SUPPORTED_KEYWORDS. Returns error strings (empty when valid)."""
    root = root if root is not None else schema
    errors: list[str] = []
    unknown = set(schema) - SUPPORTED_KEYWORDS
    if unknown:
        raise ValueError(f"schema at {where} uses unsupported keywords: {sorted(unknown)}")
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError(f"only local $ref is supported: {ref}")
        target: Any = root
        for part in ref[2:].split("/"):
            target = target[part]
        errors += validate(value, target, root, where)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, t) for t in types):
            return errors + [f"{where}: expected {'/'.join(types)}"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{where}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: must be one of {schema['enum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{where}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{where}: does not match {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{where}: below {schema['minimum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{where}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for i, item in enumerate(value):
                errors += validate(item, schema["items"], root, f"{where}[{i}]")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{where}: missing {key!r}")
        props = schema.get("properties", {})
        for key, item in value.items():
            if key in props:
                errors += validate(item, props[key], root, f"{where}.{key}")
            elif "additionalProperties" in schema:
                extra = schema["additionalProperties"]
                if extra is False:
                    errors.append(f"{where}: unexpected property {key!r}")
                elif isinstance(extra, dict):
                    errors += validate(item, extra, root, f"{where}.{key}")
    return errors


# ---------------------------------------------------------------- checks

def _safe_member(bundle: Path, rel: str) -> Path | None:
    """The file `rel` inside `bundle`, or None if it would leave the bundle."""
    if rel.startswith(("/", "\\")) or "\\" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        return None
    full = (bundle / rel).resolve()
    try:
        full.relative_to(bundle.resolve())
    except ValueError:
        return None
    return full


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def check_files(bundle: Path, manifest: dict) -> tuple[list[str], dict[str, str]]:
    errors: list[str] = []
    hashes: dict[str, str] = {}
    listed: set[str] = set()
    paths = [f["path"] for f in manifest["files"]]
    if paths != sorted(paths):
        errors.append("files: not sorted by path")
    for entry in manifest["files"]:
        rel = entry["path"]
        if rel in listed:
            errors.append(f"{rel}: listed twice")
            continue
        listed.add(rel)
        if rel in UNLISTED:
            errors.append(f"{rel}: must not be listed")
            continue
        full = _safe_member(bundle, rel)
        if full is None:
            errors.append(f"{rel}: path leaves the bundle")
            continue
        if full.is_symlink() or not full.is_file():
            errors.append(f"{rel}: missing or not a regular file")
            continue
        size = full.stat().st_size
        if size != entry["size"]:
            errors.append(f"{rel}: size {size}, manifest says {entry['size']}")
            continue
        digest = sha256_file(full)
        hashes[rel] = digest
        if digest != entry["sha256"]:
            errors.append(f"{rel}: SHA-256 mismatch")
    for path in sorted(bundle.rglob("*")):
        rel = path.relative_to(bundle).as_posix()
        if path.is_dir() and not path.is_symlink():
            continue
        if rel not in listed and rel not in UNLISTED:
            errors.append(f"{rel}: present but not in the manifest")
    return errors, hashes


def check_images(bundle: Path, manifest: dict, file_errors: list[str]) -> list[str]:
    errors: list[str] = []
    listed = {f["path"]: f for f in manifest["files"]}
    names = set()
    for image in manifest["images"]:
        name = image["name"]
        if name in names:
            errors.append(f"image {name}: listed twice")
        names.add(name)
        tag = image["ref"].rsplit(":", 1)[1]
        if tag != manifest["version"]:
            errors.append(f"image {name}: tag {tag!r} is not the bundle version {manifest['version']!r}")
        missing = [p for p in image["parts"] if p not in listed]
        if missing:
            errors.append(f"image {name}: parts not in files: {missing}")
            continue
        if sum(listed[p]["size"] for p in image["parts"]) != image["size"]:
            errors.append(f"image {name}: part sizes do not add up to {image['size']}")
            continue
        if any(e.startswith(tuple(f"{p}:" for p in image["parts"])) for e in file_errors):
            errors.append(f"image {name}: a part failed its own check")
            continue
        h = hashlib.sha256()
        for part in image["parts"]:
            with open(bundle / part, "rb") as f:
                for block in iter(lambda: f.read(CHUNK), b""):
                    h.update(block)
        if h.hexdigest() != image["sha256"]:
            errors.append(f"image {name}: SHA-256 of the whole tar does not match")
    return errors


def check_signature(bundle: Path, allowed_signers: Path, principal: str, ssh_keygen: str) -> list[str]:
    sig = bundle / "manifest.json.sig"
    if not sig.is_file():
        return ["manifest.json.sig: missing"]
    try:
        allowed_signers.resolve().relative_to(bundle.resolve())
        return ["--allowed-signers must not come from inside the bundle"]
    except ValueError:
        pass
    if not allowed_signers.is_file():
        return [f"allowed signers file not found: {allowed_signers}"]
    with open(bundle / "manifest.json", "rb") as data:
        r = subprocess.run(
            [ssh_keygen, "-Y", "verify", "-f", str(allowed_signers), "-I", principal, "-n", NAMESPACE, "-s", str(sig)],
            stdin=data, capture_output=True, text=True, timeout=60,
        )
    if r.returncode != 0:
        detail = (r.stderr or r.stdout).strip().splitlines()
        return [f"signature does not verify for {principal!r}: {detail[-1] if detail else 'ssh-keygen failed'}"]
    return []


def verify(bundle: Path, schema_path: Path, allowed_signers: Path | None, principal: str | None,
           require_release: bool, skip_signature: bool, ssh_keygen: str = "ssh-keygen") -> dict:
    report: dict[str, Any] = {"bundle": str(bundle), "ok": False, "errors": [], "checked": {}}
    errors: list[str] = report["errors"]
    try:
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        errors.append("manifest.json: missing")
        return report
    except (ValueError, UnicodeDecodeError) as e:
        errors.append(f"manifest.json: not valid JSON ({e})")
        return report
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema_errors = validate(manifest, schema)
    report["checked"]["schema"] = not schema_errors
    if schema_errors:
        errors += [f"schema: {e}" for e in schema_errors]
        return report  # the other checks rely on the manifest's shape
    report["version"] = manifest["version"]
    report["signing_status"] = manifest["signing"]["status"]

    if skip_signature:
        report["checked"]["signature"] = "skipped"
    else:
        who = principal or manifest["signing"]["principal"]
        sig_errors = check_signature(bundle, allowed_signers, who, ssh_keygen) if allowed_signers else [
            "no --allowed-signers given (or --skip-signature)"]
        errors += sig_errors
        report["checked"]["signature"] = not sig_errors
    if require_release and manifest["signing"]["status"] != "release":
        errors.append(f"signing.status is {manifest['signing']['status']!r}: not a release bundle")

    file_errors, _ = check_files(bundle, manifest)
    errors += file_errors
    report["checked"]["files"] = len(manifest["files"])
    image_errors = check_images(bundle, manifest, file_errors)
    errors += image_errors
    report["checked"]["images"] = len(manifest["images"])
    report["ok"] = not errors
    return report


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(description="Verify a Forge Office offline bundle.")
    p.add_argument("bundle", type=Path)
    p.add_argument("--allowed-signers", type=Path, help="pinned ssh allowed-signers file (outside the bundle)")
    p.add_argument("--principal", help="signer identity to require (default: the manifest's signing.principal)")
    p.add_argument("--require-release", action="store_true", help="refuse bundles marked unsigned-test")
    p.add_argument("--skip-signature", action="store_true", help="checksums and schema only")
    p.add_argument("--schema", type=Path, default=here / "manifest.schema.json")
    p.add_argument("--ssh-keygen", default=shutil.which("ssh-keygen") or "ssh-keygen")
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    args = p.parse_args(argv)
    if not args.bundle.is_dir():
        print(f"not a folder: {args.bundle}", file=sys.stderr)
        return 2
    if not args.skip_signature and not args.allowed_signers:
        print("give --allowed-signers (the pinned key), or --skip-signature", file=sys.stderr)
        return 2
    if not args.schema.is_file():
        print(f"schema not found: {args.schema}", file=sys.stderr)
        return 2
    report = verify(args.bundle, args.schema, args.allowed_signers, args.principal, args.require_release,
                    args.skip_signature, args.ssh_keygen)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for e in report["errors"]:
            print(f"FAIL {e}")
        if report["ok"]:
            print(f"OK   forge-office {report.get('version')} ({report.get('signing_status')}): "
                  f"{report['checked'].get('files')} files, {report['checked'].get('images')} images, "
                  f"signature {report['checked'].get('signature')}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    os.umask(0o022)
    sys.exit(main())

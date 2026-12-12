#!/usr/bin/env python3
"""Rules every Forge Office compose file must keep (U1 acceptance: no image names a registry).

    python check_compose.py office/deploy/compose.yaml            # the source (version still a variable)
    python check_compose.py forge-office-0.1.0/compose.yaml --rendered 0.1.0

Needs PyYAML. Exit 0 when every rule holds, 1 otherwise (each broken rule is printed).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

LOCAL_IMAGES = {"forge-office-caddy", "forge-server", "forge-office-desk", "forge-office-postgres"}
VERSION_VAR = re.compile(r"\$\{FORGE_OFFICE_VERSION(:[?-][^}]*)?\}")
# A registry is named when the first path component has a dot or a colon or is localhost, or when there is a
# slash at all (docker would read "a/b" as docker.io/a/b). Local names here have neither.
LOCAL_REF = re.compile(r"^[a-z0-9][a-z0-9._-]*:[0-9A-Za-z][0-9A-Za-z._-]*$")


def _tag_ok(ref: str, rendered: str | None) -> bool:
    if rendered is None:
        return bool(VERSION_VAR.fullmatch(ref.split(":", 1)[1])) if ":" in ref else False
    return LOCAL_REF.fullmatch(ref) is not None and ref.endswith(":" + rendered)


def check(text: str, rendered: str | None = None) -> list[str]:
    errors: list[str] = []
    if rendered is not None and "FORGE_OFFICE_VERSION" in text:
        errors.append("rendered compose still mentions FORGE_OFFICE_VERSION")
    doc = yaml.safe_load(text)
    services = doc.get("services", {})
    expected = {"caddy", "forge-server", "desk-api", "desk-worker", "desk-recalc", "postgres"}
    if set(services) != expected:
        errors.append(f"services are {sorted(services)}, expected {sorted(expected)}")
    for name, svc in services.items():
        image = svc.get("image", "")
        if "build" in svc:
            errors.append(f"{name}: has build: (images come from the bundle)")
        if svc.get("pull_policy") != "never":
            errors.append(f"{name}: pull_policy must be never")
        if "/" in image or not image:
            errors.append(f"{name}: image {image!r} names a registry or is missing")
        elif image.split(":", 1)[0] not in LOCAL_IMAGES:
            errors.append(f"{name}: image {image!r} is not one of the bundle's images")
        elif not _tag_ok(image, rendered):
            errors.append(f"{name}: image {image!r} is not tagged with the release version")
        if "healthcheck" not in svc:
            errors.append(f"{name}: no healthcheck")
        user = str(svc.get("user", ""))
        if name != "forge-server" and name not in ("desk-api", "desk-worker", "desk-recalc") and user.split(":")[0] in ("", "0", "root"):
            errors.append(f"{name}: must run as a non-root user")
        for port in svc.get("ports", []) or []:
            if not str(port).startswith("127.0.0.1:"):
                errors.append(f"{name}: publishes {port} beyond loopback (only caddy faces the network)")
    fs = services.get("forge-server", {})
    env = fs.get("environment", {}) or {}
    vols = [str(v) for v in fs.get("volumes", [])]
    if "/var/run/docker.sock:/var/run/docker.sock" not in vols:
        errors.append("forge-server: Docker socket not mounted")
    if "/srv/forge:/srv/forge" not in vols:
        errors.append("forge-server: /srv/forge not mounted at the same path")
    if env.get("FORGE_DATA_DIR") != "/srv/forge":
        errors.append("forge-server: FORGE_DATA_DIR must be /srv/forge")
    if env.get("FORGE_DESK_URL") != "http://desk-api:8790":
        errors.append("forge-server: FORGE_DESK_URL must be http://desk-api:8790")
    if str(env.get("FORGE_OFFLINE")) != "1":
        errors.append("forge-server: FORGE_OFFLINE must be 1")
    ws = str(env.get("FORGE_WORKSPACE_IMAGE", ""))
    if not ws.startswith("forge-workspace:") or "/" in ws or not _tag_ok(ws, rendered):
        errors.append(f"forge-server: FORGE_WORKSPACE_IMAGE {ws!r} is not the bundle's local image")
    env_files = [str(e) for e in fs.get("env_file", [])]
    if not any(e.endswith("/etc/forge-office/office.env}") or e == "/etc/forge-office/office.env" for e in env_files):
        errors.append("forge-server: env_file must be /etc/forge-office/office.env")
    networks = doc.get("networks", {})
    if not (networks.get("office-db") or {}).get("internal"):
        errors.append("office-db must be internal")
    for name in ("postgres", "desk-recalc"):
        nets = services.get(name, {}).get("networks", [])
        if any(not (networks.get(n) or {}).get("internal") for n in nets):
            errors.append(f"{name}: must be on internal networks only")
    if "ports" in services.get("postgres", {}):
        errors.append("postgres: must not publish ports")
    return errors


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("compose", type=Path)
    p.add_argument("--rendered", metavar="VERSION", help="the file was written by Build-Bundle for VERSION")
    args = p.parse_args(argv)
    errors = check(args.compose.read_text(encoding="utf-8"), args.rendered)
    for e in errors:
        print(f"FAIL {e}")
    if not errors:
        print(f"OK   {args.compose}: local images only, pull_policy never, healthchecks, socket and same-path mount")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

"""compose.yaml and the image recipes keep the U1 rules: local images only, never pulled, built from lock files,
non-root, health-checked, the Docker socket and /srv/forge at the same path for forge-server."""

from __future__ import annotations

import re

import check_compose
from conftest import DEPLOY

COMPOSE = (DEPLOY / "compose.yaml").read_text()


def render(text: str, version: str) -> str:
    """What Build-Bundle.ps1 does to compose.yaml (the same regular expression)."""
    return re.sub(r"\$\{FORGE_OFFICE_VERSION(:[?-][^}]*)?\}", version, text)


def test_source_compose_keeps_every_rule():
    assert check_compose.check(COMPOSE) == []


def test_rendered_compose_keeps_every_rule():
    rendered = render(COMPOSE, "0.1.0-ci.7")
    assert check_compose.check(rendered, "0.1.0-ci.7") == []


def test_no_image_line_names_a_registry():
    images = re.findall(r"^\s*image:\s*(\S+)", COMPOSE, re.M)
    assert len(images) == 4  # caddy, forge-server, the desk anchor, postgres
    for ref in images:
        assert "/" not in ref, ref
    assert len(re.findall(r"^\s*pull_policy:\s*never\s*$", COMPOSE, re.M)) == 4


def test_checker_catches_a_registry_image_and_a_pull():
    bad = COMPOSE.replace("image: forge-office-postgres:", "image: docker.io/library/postgres:", 1)
    assert any("names a registry" in e for e in check_compose.check(bad))
    bad = re.sub(r"(?m)^(\s+)pull_policy: never$", r"\1pull_policy: always", COMPOSE, count=1)
    assert any("pull_policy" in e for e in check_compose.check(bad))
    bad = COMPOSE.replace("- /srv/forge:/srv/forge", "- /srv/forge:/data", 1)
    assert any("same path" in e for e in check_compose.check(bad))
    bad = COMPOSE.replace('"127.0.0.1:8790:8790"', '"8790:8790"', 1)
    assert any("beyond loopback" in e for e in check_compose.check(bad))


def test_checker_catches_an_unrendered_version():
    assert any("still mentions" in e for e in check_compose.check(COMPOSE, "0.1.0"))


def test_build_bundle_uses_the_same_render_pattern():
    ps = (DEPLOY / "bundle" / "Build-Bundle.ps1").read_text()
    assert r"'\$\{FORGE_OFFICE_VERSION(:[?-][^}]*)?\}'" in ps


def test_images_are_built_from_lock_files_and_run_non_root():
    forge = (DEPLOY / "images" / "forge-server.Dockerfile").read_text()
    desk = (DEPLOY / "images" / "desk.Dockerfile").read_text()
    assert "COPY package.json package-lock.json" in forge and "npm ci" in forge and "npm install" not in forge
    assert "uv.lock" in desk and "uv sync --frozen" in desk
    assert re.search(r"^USER 10010", desk, re.M)
    assert "HEALTHCHECK" in forge and "HEALTHCHECK" in desk
    for font in ("fonts-vazirmatn", "fonts-noto-core"):
        assert font in desk
    for name in ("Vazirmatn", "Noto Naskh Arabic", "Noto Sans Arabic"):
        assert name in desk  # checked with fc-list at build time
    assert "libreoffice-calc-nogui" in desk


def test_powershell_stays_5_1_compatible():
    """No PowerShell 7-only syntax: ternary, null-coalescing, pipeline chains, -AsHashtable, clean blocks."""
    for script in ("Build-Bundle.ps1", "Verify-Bundle.ps1"):
        text = (DEPLOY / "bundle" / script).read_text()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        assert "??" not in code, script
        assert not re.search(r"\s\?\s[^:]+\s:\s", code), script  # $a ? b : c
        assert not re.search(r"\s(&&|\|\|)\s", code), script
        assert "-AsHashtable" not in code, script
        assert "ForEach-Object -Parallel" not in code, script

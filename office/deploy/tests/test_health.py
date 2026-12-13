"""Health checks of both installers, run for real with stub curl/docker on PATH.

- server/deploy/lib/health.sh (sourced by server/deploy/install.sh): Forge's health is checked on loopback over
  plain HTTP; the public HTTPS check retries with backoff and never fails; downloads are HTTPS-only and pinned.
- office/deploy/server/forge-office.sh: healthy means every container is healthy and Nextcloud and ONLYOFFICE
  answer on their loopback ports. The TLS check through Caddy is separate and never fatal.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1]
REPO = DEPLOY.parents[1]
HEALTH = REPO / "server" / "deploy" / "lib" / "health.sh"
INSTALL = REPO / "server" / "deploy" / "install.sh"
CLOUD_INIT = REPO / "server" / "deploy" / "cloud-init.sh"
OFFICE = DEPLOY / "server" / "forge-office.sh"

CURL_STUB = """#!/bin/bash
# stub curl: logs its arguments; answers from $STUB_DIR/codes (one HTTP code per call, last one repeats)
echo "$*" >> "$STUB_DIR/curl.log"
n=$(wc -l < "$STUB_DIR/curl.log")
code=$(sed -n "$n"p "$STUB_DIR/codes"); [ -n "$code" ] || code=$(tail -n 1 "$STUB_DIR/codes")
case " $* " in
  *" -w "*) printf '%s' "$code" ;;
  *) [ "$code" = 200 ] || exit 22; for a in "$@"; do last=$a; done
     case $last in *status.php) echo '{"installed":true}' ;; *healthcheck) echo true ;; *) echo '<html>' ;; esac ;;
esac
"""
DOCKER_STUB = """#!/bin/bash
echo "$*" >> "$STUB_DIR/docker.log"
case "$*" in
  *" ps -q "*) echo cid ;;
  inspect*) cat "$STUB_DIR/health" ;;
esac
"""


@pytest.fixture
def stub(tmp_path: Path) -> Path:
    d = tmp_path / "stub"
    d.mkdir()
    for name, body in (("curl", CURL_STUB), ("docker", DOCKER_STUB)):
        (d / name).write_text(body)
        (d / name).chmod(0o755)
    (d / "codes").write_text("200\n")
    (d / "health").write_text("healthy\n")
    (d / "curl.log").write_text("")
    return d


def bash(stub: Path, script: str, **env: str) -> subprocess.CompletedProcess[str]:
    e = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}", "STUB_DIR": str(stub), **env}
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=e, timeout=60)


def curl_calls(stub: Path) -> list[str]:
    return [line for line in (stub / "curl.log").read_text().splitlines() if line]


# ---------------------------------------------------------------------------- server/deploy (Forge on a VPS)


def test_local_health_is_plain_http_on_loopback(stub: Path) -> None:
    (stub / "codes").write_text("000\n000\n401\n")  # not up, not up, then up (401: wants the app token)
    r = bash(stub, f". {HEALTH}; wait_local_health", FORGE_HEALTH_INTERVAL="0")
    assert r.returncode == 0, r.stderr
    calls = curl_calls(stub)
    assert len(calls) == 3
    assert all("http://127.0.0.1:8787/health" in c and "--resolve" not in c and "https" not in c for c in calls)


def test_local_health_gives_up_after_its_timeout(stub: Path) -> None:
    (stub / "codes").write_text("502\n")
    r = bash(stub, f". {HEALTH}; wait_local_health '' 1", FORGE_HEALTH_INTERVAL="0.2")
    assert r.returncode == 1 and "did not answer" in r.stderr and "HTTP 502" in r.stderr


def test_public_https_retries_with_backoff_and_never_fails(stub: Path) -> None:
    (stub / "codes").write_text("000\n")
    r = bash(stub, f". {HEALTH}; sleep() {{ echo \"sleep $1\" >&2; }}; check_public_https https://forge.example.test/; echo rc=$?",
             FORGE_TLS_TRIES="4", FORGE_TLS_DELAY="5")
    assert "rc=0" in r.stdout
    assert re.findall(r"sleep (\d+)", r.stderr) == ["5", "10", "20"]  # backoff, no sleep after the last try
    assert len(curl_calls(stub)) == 4 and "does not fail the install" in r.stderr
    (stub / "curl.log").write_text("")
    (stub / "codes").write_text("200\n")
    r = bash(stub, f". {HEALTH}; check_public_https https://forge.example.test")
    assert r.returncode == 0 and "Public HTTPS OK" in r.stderr and len(curl_calls(stub)) == 1


def test_dry_run_touches_nothing(stub: Path) -> None:
    r = bash(stub, f". {HEALTH}; wait_local_health && check_public_https https://x.test && fetch_verified https://x.test/a.sh /nonexistent/a.sh",
             FORGE_DRY_RUN="1")
    assert r.returncode == 0 and r.stderr.count("[dry-run]") == 3
    assert curl_calls(stub) == []


@pytest.mark.skipif(not shutil.which("sha256sum"), reason="needs sha256sum")
def test_downloads_are_https_only_and_checked_against_a_pin(stub: Path, tmp_path: Path) -> None:
    real = tmp_path / "real-curl"
    real.write_text('#!/bin/bash\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && { echo "echo hi" > "$2"; }; shift; done\n')
    real.chmod(0o755)
    shutil.copy(real, stub / "curl")
    out = tmp_path / "x.sh"
    r = bash(stub, f". {HEALTH}; fetch_verified http://get.example.test/x.sh {out}")
    assert r.returncode == 1 and "non-HTTPS" in r.stderr
    r = bash(stub, f". {HEALTH}; fetch_verified https://get.example.test/x.sh {out} {'0' * 64}")
    assert r.returncode == 1 and "checksum mismatch" in r.stderr and not out.exists()
    good = subprocess.run(["sha256sum"], input="echo hi\n", capture_output=True, text=True).stdout.split()[0]
    r = bash(stub, f". {HEALTH}; fetch_verified https://get.example.test/x.sh {out} {good}")
    assert r.returncode == 0 and "matches the pin" in r.stderr


def test_install_script_rules() -> None:
    s = INSTALL.read_text()
    assert not re.search(r"curl[^\n|]*\|\s*(sh|bash)", s), "no curl | sh: download, verify, then run"
    assert "--resolve" not in s
    assert "wait_local_health" in s and "check_public_https" in s
    # the image is optional once Forge is healthy: its own exit code, so the updater keeps the release
    assert 'exit "$EX_PARTIAL"' in s and "EX_PARTIAL=75" in s
    assert "rev-parse --abbrev-ref HEAD" not in s  # a detached clone would write FORGE_BRANCH=HEAD
    c = CLOUD_INIT.read_text()
    assert 'BRANCH="__BRANCH__"' in c and 'git clone --depth 1 "__REPO__"' in c


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed (runs in CI)")
def test_shellcheck_is_clean() -> None:
    r = subprocess.run(["shellcheck", "-x", str(INSTALL), str(HEALTH), str(CLOUD_INIT), str(OFFICE)],
                       capture_output=True, text=True, cwd=REPO)
    assert r.returncode == 0, r.stdout


# ---------------------------------------------------------------------------- office/deploy (forge-office.sh)


def office(stub: Path, tmp_path: Path, tail: str, **env: str) -> subprocess.CompletedProcess[str]:
    body = OFFICE.read_text().replace('main "$@"\n', "")
    envf = tmp_path / "office.env"
    envf.write_text("FORGE_OFFICE_HOST=office.example.test\n")
    h = tmp_path / "h.sh"
    h.write_text(body + f"\nOFFICE_ENV={envf}; CURRENT={tmp_path}/current; DATA={tmp_path}\n" + tail + "\n")
    return bash(stub, f"bash {h}", **env)


def test_office_health_does_not_depend_on_tls(stub: Path, tmp_path: Path) -> None:
    r = office(stub, tmp_path, "wait_healthy; echo rc=$?")
    assert "rc=0" in r.stdout, r.stderr
    calls = curl_calls(stub)
    assert [c.split()[-1] for c in calls] == ["http://127.0.0.1:8080/status.php", "http://127.0.0.1:8088/healthcheck"]
    assert not any("--resolve" in c or "https://" in c for c in calls)


def test_office_waits_for_unhealthy_containers_then_reports(stub: Path, tmp_path: Path) -> None:
    (stub / "health").write_text("starting\n")
    r = office(stub, tmp_path, "wait_healthy || echo rc=$?", FO_HEALTH_TIMEOUT="0", FO_HEALTH_INTERVAL="0")  # set -e
    assert "rc=1" in r.stdout and "not healthy: caddy=starting" in r.stderr
    assert curl_calls(stub) == []  # no HTTP checks until the containers are healthy


def test_office_tls_check_is_separate_and_never_fatal(stub: Path, tmp_path: Path) -> None:
    (stub / "codes").write_text("000\n")
    r = office(stub, tmp_path, "sleep() { :; }; check_tls; echo rc=$?", FO_TLS_TRIES="3", FO_TLS_DELAY="1")
    assert "rc=0" in r.stdout and "does not fail the install" in r.stderr
    assert len(curl_calls(stub)) == 3 and all("--resolve" in c for c in curl_calls(stub))
    r = office(stub, tmp_path, "check_tls; echo rc=$?", FO_TLS_CHECK="0")
    assert "rc=0" in r.stdout and "skipped" in r.stderr

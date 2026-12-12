"""Static checks of the Forge Office package: compose rules, the server script's contract with the Windows
scripts, PowerShell 5.1 syntax, and the CI workflow's supply-chain rules. Docker-level behaviour is tested in CI
(.github/workflows/office-bundle.yml)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

DEPLOY = Path(__file__).resolve().parents[1]
REPO = DEPLOY.parents[1]
COMPOSE_TEXT = (DEPLOY / "compose.yaml").read_text()
COMPOSE = yaml.safe_load(COMPOSE_TEXT)
SCRIPT = DEPLOY / "server" / "forge-office.sh"
WORKFLOW = REPO / ".github" / "workflows" / "office-bundle.yml"
PS_FILES = sorted((DEPLOY / "windows").glob("*.ps1")) + [DEPLOY / "bundle" / "Build-Bundle.ps1"]

SERVICES = {"caddy", "forge-server", "nextcloud", "nextcloud-db", "redis", "onlyoffice"}


def test_stack_has_exactly_the_planned_services():
    assert set(COMPOSE["services"]) == SERVICES


def test_every_image_is_local_versioned_and_never_pulled():
    for name, svc in COMPOSE["services"].items():
        image = svc["image"]
        assert re.fullmatch(r"forge-office-[a-z]+:__VERSION__", image), (name, image)
        assert svc["pull_policy"] == "never", name
        assert "healthcheck" in svc, name


def test_published_ports_are_loopback_only():
    for name, svc in COMPOSE["services"].items():
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)


def test_forge_server_contract():
    f = COMPOSE["services"]["forge-server"]
    assert f["network_mode"] == "host"
    assert "/var/run/docker.sock:/var/run/docker.sock" in f["volumes"]
    assert "/srv/forge:/srv/forge" in f["volumes"]  # same path: team-machine bind mounts resolve on the host
    assert "/srv/forge-office/shared:/srv/forge-office/shared" in f["volumes"]
    env = f["environment"]
    assert env["FORGE_ENV_FILE"] == "/srv/forge/config/forge.env"
    assert env["FORGE_WORKSPACE_IMAGE"] == "forge-office-workspace:__VERSION__"
    # model settings come from the env file / Settings screen, not from compose (env_file would override them)
    assert "env_file" not in f
    assert not any(k.startswith("MODEL_") for k in env)


def test_databases_have_no_route_out():
    assert COMPOSE["networks"]["nc-db"]["internal"] is True
    assert COMPOSE["services"]["nextcloud-db"]["networks"] == ["nc-db"]
    assert COMPOSE["services"]["redis"]["networks"] == ["nc-db"]


def test_onlyoffice_jwt_and_plugin_folder():
    o = COMPOSE["services"]["onlyoffice"]
    assert o["environment"]["JWT_ENABLED"] == "true"
    assert o["environment"]["JWT_SECRET"].startswith("${ONLYOFFICE_JWT_SECRET")
    assert "/srv/forge-office/onlyoffice-plugins:/var/www/onlyoffice/documentserver/sdkjs-plugins" in o["volumes"]


def test_nextcloud_shares_the_ai_workspace():
    assert "/srv/forge-office/shared:/srv/forge-office/shared" in COMPOSE["services"]["nextcloud"]["volumes"]
    text = SCRIPT.read_text()
    assert 'files_external:create "AI Workspace" local null::null -c datadir="$SHARED"' in text
    assert "filesystem_check_changes 1" in text


def test_caddy_routes_one_host():
    caddy = (DEPLOY / "caddy" / "Caddyfile").read_text()
    assert "handle_path /ds/*" in caddy and "127.0.0.1:8088" in caddy
    assert "reverse_proxy 127.0.0.1:8080" in caddy
    assert "{$FORGE_OFFICE_HOST}:8443" in caddy and "127.0.0.1:8787" in caddy


def test_every_compose_variable_is_written_by_install():
    script = SCRIPT.read_text()
    names = set(re.findall(r"\$\{([A-Z_]+)", COMPOSE_TEXT)) - {"NEXTCLOUD_ADMIN_USER"}
    for name in names:
        assert re.search(rf"^{name}=", script, re.M), name


def test_secrets_never_reach_a_command_line_in_the_windows_scripts():
    common = (DEPLOY / "windows" / "ForgeOffice.Common.ps1").read_text()
    assert "RedirectStandardInput = $true" in common
    for script in ("Install-ForgeOffice.ps1", "Update-ForgeOffice.ps1"):
        text = (DEPLOY / "windows" / script).read_text()
        assert "Read-Host -AsSecureString \"sudo password" in text
        assert "sudo -k -S -p ''" in text
        # the password and the key travel only in $stdin, never in the remote command string
        cmd = re.search(r'Invoke-Remote \$Server \$User \$KeyFile "(sudo[^"]*)"', text).group(1)
        assert "$sudo" not in cmd and "modelKey" not in cmd and "stdin" not in cmd


def test_install_input_protocol_matches():
    install = (DEPLOY / "windows" / "Install-ForgeOffice.ps1").read_text()
    script = SCRIPT.read_text()
    for key in ("HOST", "MODEL_BASE_URL", "MODEL_API_KEY", "MODEL_PROVIDER"):
        assert f'"{key}=' in install and f"{key}=*)" in script, key
    assert "'FORGE-OFFICE-INPUT'" in install and "= FORGE-OFFICE-INPUT ]" in script
    assert "'END'" in install and '= END ]' in script


def test_server_script_reads_answers_from_stdin(tmp_path):
    """read_answers parses the Windows script's stdin, ignoring the sudo line before the marker."""
    harness = tmp_path / "h.sh"
    body = SCRIPT.read_text().replace('main "$@"\n', "")
    harness.write_text(body + '\nread_answers; printf "%s|%s|%s|%s\\n" "$HOST" "$MODEL_BASE_URL" "$MODEL_API_KEY" "$MODEL_PROVIDER"\n')
    stdin = "s3cret-sudo\nFORGE-OFFICE-INPUT\nHOST=10.1.2.3\nMODEL_BASE_URL=http://10.0.0.5:4000\nMODEL_API_KEY=k-1\nMODEL_PROVIDER=\nEND\n"
    out = subprocess.run(["bash", str(harness)], input=stdin, capture_output=True, text=True, check=True).stdout
    assert out.strip() == "10.1.2.3|http://10.0.0.5:4000|k-1|openai"
    bad = stdin.replace("HOST=10.1.2.3", "HOST=10.1.2.3;rm")
    r = subprocess.run(["bash", str(harness)], input=bad, capture_output=True, text=True)
    assert r.returncode != 0 and "bad host" in r.stderr


def test_powershell_stays_5_1_compatible():
    """No PowerShell 7-only syntax: ternary, null-coalescing, pipeline chains, -AsHashtable, -Parallel."""
    for path in PS_FILES:
        text = path.read_text()
        assert text.isascii(), path.name  # 5.1 reads BOM-less files as ANSI
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        assert "??" not in code, path.name
        assert not re.search(r"\s\?\s[^:]+\s:\s", code), path.name
        assert not re.search(r"\s(&&|\|\|)\s", code), path.name
        assert "-AsHashtable" not in code, path.name
        assert "ForEach-Object -Parallel" not in code, path.name


def test_upstream_images_are_pinned_by_digest():
    ps = (DEPLOY / "bundle" / "Build-Bundle.ps1").read_text()
    for name in ("Caddy", "Postgres", "Redis", "Nextcloud", "Onlyoffice"):
        m = re.search(rf"\${name}Image = '([^']+)'", ps)
        assert m and re.search(r"@sha256:[0-9a-f]{64}$", m.group(1)), name


def test_workflow_actions_pinned_and_secret_scoped():
    wf = yaml.safe_load(WORKFLOW.read_text())
    text = WORKFLOW.read_text()
    for uses in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses), uses
    jobs = wf["jobs"]
    holders = [name for name, job in jobs.items() if "FORGE_OFFICE_SIGNING_KEY" in yaml.safe_dump(job)]
    assert holders == ["release-sign"]
    sign = jobs["release-sign"]
    assert sign["environment"] == "release"
    assert "startsWith(github.ref, 'refs/tags/v')" in sign["if"]
    assert not any("uses" in step for step in sign["steps"])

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

SERVICES = {"caddy", "forge-server", "nextcloud", "nextcloud-db", "redis", "onlyoffice", "desk-api", "coedit-relay"}


def test_stack_has_exactly_the_planned_services():
    assert set(COMPOSE["services"]) == SERVICES


def test_every_image_is_local_versioned_and_never_pulled():
    for name, svc in COMPOSE["services"].items():
        image = svc["image"]
        assert re.fullmatch(r"forge-office-[a-z]+:__VERSION__", image), (name, image)
        assert svc["pull_policy"] == "never", name
        assert "healthcheck" in svc, name


def test_desk_is_part_of_the_main_stack():
    """The Desk (Office tools, file index) runs in the main compose.yaml, not an overlay: loopback only, no
    credentials of its own (Forge's token hash is mounted read-only)."""
    assert not (DEPLOY / "compose.desk.yaml").exists() and not (DEPLOY / "compose.coedit.yaml").exists()
    d = COMPOSE["services"]["desk-api"]
    assert d["image"] == "forge-office-desk:__VERSION__"
    assert d["network_mode"] == "host" and d["read_only"] is True and d["user"] == "10002:10002"
    assert d["environment"]["DESK_HOST"] == "127.0.0.1" and d["environment"]["DESK_PORT"] == "8790"
    assert "/srv/forge/office/desk-access:/run/forge-desk:ro" in d["volumes"]
    assert not any("PASSWORD" in k or "TOKEN" in k and "FILE" not in k for k in d["environment"])


def test_forge_is_wired_to_the_desk_and_the_editor_by_compose():
    env = COMPOSE["services"]["forge-server"]["environment"]
    assert env["FORGE_DESK_URL"] == "http://127.0.0.1:8790"
    assert env["FORGE_INDEX_INTERVAL_MIN"] == "15"
    assert env["FORGE_ONLYOFFICE_URL"] == "https://${FORGE_OFFICE_HOST}/ds"
    assert env["FORGE_ONLYOFFICE_INTERNAL_URL"] == "http://127.0.0.1:8088"  # host network: the published port
    relay_ip = COMPOSE["services"]["coedit-relay"]["networks"]["ds"]["ipv4_address"]
    assert env["FORGE_COEDIT_CALLBACK_URL"] == f"http://{relay_ip}:8789"
    sock = env["FORGE_COEDIT_SOCKET"]
    run_dir = sock.rsplit("/", 1)[0]
    assert f"{run_dir}:{run_dir}" in COMPOSE["services"]["forge-server"]["volumes"]
    assert f"{run_dir}:/run/forge-coedit:ro" in COMPOSE["services"]["coedit-relay"]["volumes"]
    assert not any(k.endswith("JWT_SECRET") or "PASSWORD" in k for k in env)  # secrets reach the vault via the seed


def test_relay_forwards_only_the_coedit_routes():
    r = COMPOSE["services"]["coedit-relay"]
    assert r["image"] == "forge-office-caddy:__VERSION__" and "ports" not in r and "network_mode" not in r
    assert list(r["networks"]) == ["ds"] and r["read_only"] is True and r["cap_drop"] == ["ALL"]
    assert "./caddy/Caddyfile.coedit:/etc/caddy/Caddyfile:ro" in r["volumes"]
    caddy = (DEPLOY / "caddy" / "Caddyfile.coedit").read_text()
    code = "\n".join(line for line in caddy.splitlines() if not line.lstrip().startswith("#"))
    assert "path_regexp ^/coedit/file/ced_[0-9A-Za-z]+$" in code and "path_regexp ^/coedit/callback/ced_[0-9A-Za-z]+$" in code
    assert code.count("reverse_proxy unix//run/forge-coedit/coedit.sock") == 2
    assert "respond 404" in code and "8787" not in code and "172.31.252.1" not in code
    script = SCRIPT.read_text()
    assert f"DS_RELAY_IP={r['networks']['ds']['ipv4_address']}" in script
    assert 'cp "$b/caddy/Caddyfile.coedit"' in script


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
    # only the live-sheet bridge is proxied to Forge on the main host, before Nextcloud's catch-all
    main = caddy.split("{$FORGE_OFFICE_HOST}:8443")[0]
    assert main.index("handle /livesheet/*") < main.index("reverse_proxy 127.0.0.1:8080")
    assert main.count("127.0.0.1:8787") == 1


def test_forge_office_integration_env():
    env = COMPOSE["services"]["forge-server"]["environment"]
    assert env["FORGE_OFFICE_SHARED_DIR"] == "/srv/forge-office/shared"
    assert env["NEXTCLOUD_INTERNAL_URL"] == "http://127.0.0.1:8080"
    script = SCRIPT.read_text()
    assert 'echo "FORGE_PUBLIC_URL=https://$HOST:8443"' in script
    assert "trusted_domains 3 --value=127.0.0.1" in script
    assert '"name":"AI Tasks","url":"https://%s:8443/app/tasks"' in script
    ps = (DEPLOY / "bundle" / "Build-Bundle.ps1").read_text()
    assert "@('onlyoffice', 'external')" in ps
    assert 'window.FORGE_BASE = `"`";' in ps


def test_plugin_accepts_an_empty_forge_base():
    js = (REPO / "office" / "onlyoffice-plugin" / "forge-ai" / "forge-ai.js").read_text()
    assert 'typeof window.FORGE_BASE === "string"' in js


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


# --- signatures fail closed ---------------------------------------------------------------------------------

import shutil  # noqa: E402

import pytest  # noqa: E402


def gnu_tools() -> bool:
    if not shutil.which("sha256sum") or not shutil.which("ssh-keygen"):
        return False
    r = subprocess.run(["find", "--version"], capture_output=True, text=True)
    return r.returncode == 0 and "GNU" in r.stdout


def harness(tmp_path: Path, tail: str) -> Path:
    """The server script without its main call, with paths moved into tmp_path, followed by `tail`."""
    body = SCRIPT.read_text().replace('main "$@"\n', "")
    etc = tmp_path / "etc"
    etc.mkdir(exist_ok=True)
    rel = tmp_path / "releases"
    rel.mkdir(exist_ok=True)
    h = tmp_path / "h.sh"
    h.write_text(body + f'\nETC={etc}; SIGNERS={etc}/allowed_signers; RELEASES={rel}; CURRENT={tmp_path}/current\n' + tail + "\n")
    return h


def make_bundle(tmp_path: Path, key: Path | None) -> Path:
    b = tmp_path / "forge-office-9.9.9"
    (b / "images").mkdir(parents=True)
    (b / "VERSION").write_text("9.9.9\n")
    (b / "compose.yaml").write_text("services: {}\n")
    (b / "images" / "x.tar.gz").write_bytes(b"\x1f\x8b fake")
    sums = subprocess.run("find . -type f -printf '%P\\n' | LC_ALL=C sort | xargs sha256sum", shell=True, cwd=b,
                          capture_output=True, text=True, check=True).stdout
    (b / "SHA256SUMS").write_text(sums)
    if key:
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", "forge-office-bundle", str(b / "SHA256SUMS")], check=True)
    return b


def run(h: Path, *args: str):
    return subprocess.run(["bash", str(h), *args], capture_output=True, text=True)


@pytest.mark.skipif(not gnu_tools(), reason="needs GNU find, sha256sum and ssh-keygen (runs in CI)")
def test_verify_bundle_fails_closed(tmp_path):
    key = tmp_path / "rel"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    pub = (tmp_path / "rel.pub").read_text().strip()
    signed = make_bundle(tmp_path / "s", key)
    unsigned = make_bundle(tmp_path / "u", None)
    pin = f'printf \'forge-office-release namespaces="forge-office-bundle" %s\\n\' "{pub}" > "$SIGNERS"'

    # no key pinned, no flag: refused; with the flag: accepted with a warning
    r = run(harness(tmp_path, 'verify_bundle "$1" "$2"'), str(unsigned), "0")
    assert r.returncode != 0 and "no valid release signature" in r.stderr
    r = run(harness(tmp_path, 'verify_bundle "$1" "$2"'), str(unsigned), "1")
    assert r.returncode == 0 and "NO VALID RELEASE SIGNATURE" in r.stderr
    # key pinned: a release-signed bundle passes, an unsigned one is refused without the flag
    r = run(harness(tmp_path, pin + '; verify_bundle "$1" "$2"'), str(signed), "0")
    assert r.returncode == 0 and "Release signature verified" in r.stderr
    r = run(harness(tmp_path, pin + '; verify_bundle "$1" "$2"'), str(unsigned), "0")
    assert r.returncode != 0
    # a signature by another key does not count
    other = tmp_path / "other"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(other)], check=True)
    forged = make_bundle(tmp_path / "f", other)
    r = run(harness(tmp_path, pin + '; verify_bundle "$1" "$2"'), str(forged), "0")
    assert r.returncode != 0
    # a changed byte fails before any signature question, even with the flag
    (signed / "compose.yaml").write_text("services: {x: 1}\n")
    r = run(harness(tmp_path, pin + '; verify_bundle "$1" "$2"'), str(signed), "1")
    assert r.returncode != 0 and "checksum mismatch" in r.stderr


def test_update_runs_only_from_the_installed_tool(tmp_path):
    (tmp_path / "rel1").mkdir()
    (tmp_path / "current").symlink_to(tmp_path / "rel1")
    r = run(harness(tmp_path, 'cmd_update --accept-test-bundle "$1"'), str(tmp_path))
    assert r.returncode != 0 and "installed tool" in r.stderr


def test_install_pins_the_release_key_from_its_own_copy(tmp_path):
    h = harness(tmp_path, "RELEASE_PUBKEY='ssh-ed25519 AAAAtest k'; pin_release_key; cat \"$SIGNERS\"")
    r = run(h)
    assert r.returncode == 0
    assert r.stdout.strip() == 'forge-office-release namespaces="forge-office-bundle" ssh-ed25519 AAAAtest k'
    # empty key (the placeholder): nothing pinned
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    h = harness(fresh, 'pin_release_key; test ! -e "$SIGNERS"')
    assert run(h).returncode == 0


def test_release_key_constant_is_the_same_on_both_sides():
    sh = re.search(r"^RELEASE_PUBKEY='([^']*)'$", SCRIPT.read_text(), re.M).group(1)
    ps = re.search(r"^\$script:ReleasePublicKey = '([^']*)'$", (DEPLOY / "windows" / "ForgeOffice.Common.ps1").read_text(), re.M).group(1)
    assert sh == ps


def test_windows_accepts_only_trusted_runs_and_verifies_before_copying():
    common = (DEPLOY / "windows" / "ForgeOffice.Common.ps1").read_text()
    trusted = common[common.index("function Test-TrustedRun"):common.index("function Get-LatestBundle")]
    for needle in ("$script:WorkflowPath", "'push'", "$Run.repository.id", "$Run.head_repository.id",
                   "$script:MainBranch", "-like 'v*'"):
        assert needle in trusted, needle
    assert "$script:WorkflowPath = '.github/workflows/office-bundle.yml'" in common
    get = common[common.index("function Get-LatestBundle"):common.index("function Test-BundleIntegrity")]
    assert "head_repository_id -eq $repoId" in get and "Test-TrustedRun $run $repoId" in get
    assert "/releases?" in get  # a v* release is preferred
    verify = common[common.index("function Test-BundleIntegrity"):]
    assert "'-Y', 'verify'" in verify and "-AcceptUnsignedTestBundle" in verify
    for script in ("Install-ForgeOffice.ps1", "Update-ForgeOffice.ps1"):
        text = (DEPLOY / "windows" / script).read_text()
        assert "[switch]$AcceptUnsignedTestBundle" in text
        assert text.index("Test-BundleIntegrity $dir") < text.index("Copy-BundleToServer $Server")
    update = (DEPLOY / "windows" / "Update-ForgeOffice.ps1").read_text()
    assert "forge-office update $flag" in update and "forge-office.sh' update" not in update


# --- ONLYOFFICE network isolation --------------------------------------------------------------------------

def test_onlyoffice_reaches_only_nextcloud():
    o = COMPOSE["services"]["onlyoffice"]
    assert o["environment"]["ALLOW_PRIVATE_IP_ADDRESS"] == "false"
    assert o["environment"]["ALLOW_META_IP_ADDRESS"] == "false"
    assert list(o["networks"]) == ["ds"]
    members = sorted(n for n, s in COMPOSE["services"].items() if "ds" in (s.get("networks") or {}))
    assert members == ["coedit-relay", "nextcloud", "onlyoffice"]
    nc_ip = COMPOSE["services"]["nextcloud"]["networks"]["ds"]["ipv4_address"]
    text = SCRIPT.read_text()
    assert f"DS_NEXTCLOUD_IP={nc_ip}" in text
    assert '"allowPrivateIPAddress": false' in text and '"allowMetaIPAddress": false' in text
    assert '"allowIPAddressList": ["$DS_NEXTCLOUD_IP", "$DS_RELAY_IP"]' in text
    assert '"allowIPAddressList": ["$DS_NET_GATEWAY' not in text
    assert '{ "address": "*", "allowed": false }' in text
    assert ("/srv/forge-office/onlyoffice/local-production-linux.json:"
            "/etc/onlyoffice/documentserver/local-production-linux.json:ro") in o["volumes"]

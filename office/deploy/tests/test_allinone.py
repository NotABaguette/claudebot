"""The all-in-one installer, run for real with stub docker/occ/curl on PATH: secrets generated once and never
printed, the Nextcloud service account and app password, the one-shot seed for Forge, ONLYOFFICE's allow-list
(Nextcloud + the relay, never the gateway), the summary, uninstall, and the Mac bundle builder."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest
import yaml

DEPLOY = Path(__file__).resolve().parents[1]
REPO = DEPLOY.parents[1]
OFFICE = DEPLOY / "server" / "forge-office.sh"
BUILDER = DEPLOY / "bundle" / "build-bundle.sh"
PS_BUILDER = DEPLOY / "bundle" / "Build-Bundle.ps1"
COMPOSE = yaml.safe_load((DEPLOY / "compose.yaml").read_text())

APP_PW = "AbCdE-FgHiJ-KlMnO-PqRsT-UvWxY"
ADMIN_PW = "admin-pw-NEVER-PRINTED-123"
APP_TOKEN = "forge-app-token-NEVER-PRINTED-0123456789"

DOCKER_STUB = r"""#!/bin/bash
# stub docker for forge-office.sh: logs argv (and which secret env vars it was handed, never their values)
echo "$*" >> "$STUB_DIR/docker.log"
[ -n "${OC_PASS:-}" ] && echo "OC_PASS=$OC_PASS" >> "$STUB_DIR/env.log"
[ -n "${NC_PASS:-}" ] && echo "NC_PASS=$NC_PASS" >> "$STUB_DIR/env.log"
case "$*" in
  *" ps -q "*) echo cid ;;
  inspect*) cat "$STUB_DIR/health" ;;
  *"occ user:info"*) exit "$(cat "$STUB_DIR/user_missing" 2>/dev/null || echo 0)" ;;
  *"occ user:add "*) : ;;
  *"occ user:auth-tokens:add"*) printf 'app password:\r\n%s\n' "$(cat "$STUB_DIR/new_app_pw")" ;;
  *"exec -T onlyoffice curl"*"/coedit/callback/"*) printf '%s' "$(cat "$STUB_DIR/callback_code" 2>/dev/null || echo 403)" ;;
  *"exec -T onlyoffice curl"*) printf '404' ;;
  *" restart forge-server"*) [ "${STUB_IMPORT:-1}" = 1 ] && rm -f "$SEED" ;;
  *"ps -aq --filter label=forge.chat"*) printf 't1\nt2\n' ;;
  "image ls"*) printf 'forge-office-server:1.0\nforge-office-desk:1.0\nubuntu:24.04\n' ;;
esac
exit 0
"""

CURL_STUB = r"""#!/bin/bash
# stub curl: WebDAV checks read "user = ..." from stdin (-K -) and pass when the password is $STUB_DIR/valid_pw
echo "$*" >> "$STUB_DIR/curl.log"
last=""; for a in "$@"; do last=$a; done
case " $* " in
  *" -K - "*) cred=$(cat); want="user = \"forgedesk:$(cat "$STUB_DIR/valid_pw" 2>/dev/null)\""
              if [ "$cred" = "$want" ]; then printf 207; else printf 401; fi ;;
  *" -w "*) printf 200 ;;
  *) case $last in *status.php) echo '{"installed":true}' ;; *healthcheck) echo true ;;
       *api.js) echo 'window.DocsAPI = {}' ;; *) echo '<html>' ;; esac ;;
esac
"""


@pytest.fixture
def env(tmp_path: Path) -> dict:
    stub = tmp_path / "stub"
    stub.mkdir()
    for name, body in (("docker", DOCKER_STUB), ("curl", CURL_STUB)):
        (stub / name).write_text(body.replace("${", "$" + "{"))
        (stub / name).chmod(0o755)
    (stub / "health").write_text("healthy\n")
    (stub / "new_app_pw").write_text(APP_PW)
    for f in ("docker.log", "curl.log", "env.log"):
        (stub / f).write_text("")
    etc = tmp_path / "etc"
    etc.mkdir()
    fdata = tmp_path / "srv-forge"
    (fdata / "config").mkdir(parents=True)
    office_env = etc / "office.env"
    office_env.write_text(f"FORGE_OFFICE_HOST=office.example.test\nNEXTCLOUD_ADMIN_USER=admin\nNEXTCLOUD_ADMIN_PASSWORD={ADMIN_PW}\n")
    (fdata / "config" / "forge.env").write_text(f"APP_TOKEN={APP_TOKEN}\n")
    return {"tmp": tmp_path, "stub": stub, "etc": etc, "fdata": fdata, "office_env": office_env,
            "seed": fdata / "config" / "office-seed.env"}


def run(e: dict, tail: str, **extra: str) -> subprocess.CompletedProcess[str]:
    body = OFFICE.read_text().replace('main "$@"\n', "")
    t = e["tmp"]
    paths = (f"\nETC={e['etc']}; OFFICE_ENV={e['office_env']}; FORGE_DATA={e['fdata']}; FORGE_ENV={e['fdata']}/config/forge.env; "
             f"SEED_FILE={e['seed']}; CURRENT={t}/opt/current; OPT={t}/opt; DATA={t}/data; SBIN_LINK={t}/sbin-forge-office\n")
    h = t / "h.sh"
    h.write_text(body + paths + tail + "\n")
    environ = {**os.environ, "PATH": f"{e['stub']}:{os.environ['PATH']}", "STUB_DIR": str(e["stub"]), "SEED": str(e["seed"]), **extra}
    return subprocess.run(["bash", str(h)], capture_output=True, text=True, env=environ, timeout=60, stdin=subprocess.DEVNULL)


def kv(path: Path) -> dict:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.startswith("#"))


# --------------------------------------------------------------------------------------------- secrets


def test_jwt_and_service_password_are_generated_once_and_never_rotated(env):
    r = run(env, "ensure_env_keys")
    assert r.returncode == 0, r.stderr
    first = kv(env["office_env"])
    assert len(first["ONLYOFFICE_JWT_SECRET"]) == 40 and len(first["FORGE_DESK_NC_PASSWORD"]) == 32
    assert oct(env["office_env"].stat().st_mode & 0o777) == "0o600"
    run(env, "ensure_env_keys; ensure_env_keys")
    assert kv(env["office_env"]) == first
    for secret in first.values():
        assert secret not in r.stdout + r.stderr


def test_service_user_and_app_password_are_created_without_secrets_on_a_command_line(env):
    run(env, "ensure_env_keys")
    (env["stub"] / "user_missing").write_text("1")
    r = run(env, "ensure_desk_account")
    assert r.returncode == 0, r.stderr
    vals = kv(env["office_env"])
    assert vals["FORGE_DESK_APP_PASSWORD"] == APP_PW  # the CR after "app password:" is not taken for it
    docker = (env["stub"] / "docker.log").read_text()
    assert "-e OC_PASS -u www-data nextcloud php occ user:add --password-from-env" in docker
    assert "-e NC_PASS -u www-data nextcloud php occ user:auth-tokens:add --password-from-env forgedesk" in docker
    # passed through the environment by name, never as argv
    assert vals["FORGE_DESK_NC_PASSWORD"] not in docker and APP_PW not in docker
    assert f"OC_PASS={vals['FORGE_DESK_NC_PASSWORD']}" in (env["stub"] / "env.log").read_text()
    assert APP_PW not in r.stdout + r.stderr and vals["FORGE_DESK_NC_PASSWORD"] not in r.stdout + r.stderr


def test_a_valid_app_password_is_kept_and_a_revoked_one_replaced(env):
    run(env, "ensure_env_keys")
    run(env, "ensure_desk_account")
    (env["stub"] / "valid_pw").write_text(APP_PW)
    (env["stub"] / "docker.log").write_text("")
    r = run(env, "ensure_desk_account")
    assert r.returncode == 0 and "valid: kept" in r.stderr
    assert "auth-tokens:add" not in (env["stub"] / "docker.log").read_text()
    assert "user:add " not in (env["stub"] / "docker.log").read_text()  # the user exists
    # the password goes to curl on stdin (-K -), never in its arguments
    assert APP_PW not in (env["stub"] / "curl.log").read_text()
    # revoked in Nextcloud: a new one replaces it
    (env["stub"] / "valid_pw").write_text("something-else")
    (env["stub"] / "new_app_pw").write_text("ZzZzZ-YyYyY-XxXxX-WwWwW-VvVvV")
    run(env, "ensure_desk_account")
    assert kv(env["office_env"])["FORGE_DESK_APP_PASSWORD"] == "ZzZzZ-YyYyY-XxXxX-WwWwW-VvVvV"
    assert list(kv(env["office_env"])).count("FORGE_DESK_APP_PASSWORD") == 1


def test_seed_hands_the_same_values_to_forge_and_waits_for_the_import(env):
    run(env, "ensure_env_keys")
    (env["stub"] / "user_missing").write_text("1")
    r = run(env, "wire_office", STUB_IMPORT="0", FO_SEED_TIMEOUT="0")
    assert r.returncode != 0 and "has not taken" in r.stderr
    seed = env["seed"]
    assert oct(seed.stat().st_mode & 0o777) == "0o600"
    vals = kv(env["office_env"])
    assert kv(seed) == {"ONLYOFFICE_JWT_SECRET": vals["ONLYOFFICE_JWT_SECRET"], "NEXTCLOUD_URL": "http://127.0.0.1:8080",
                        "NEXTCLOUD_USER": "forgedesk", "NEXTCLOUD_APP_PASSWORD": APP_PW, "NEXTCLOUD_ROOT": "/AI Workspace"}
    assert "restart forge-server" in (env["stub"] / "docker.log").read_text()
    # Forge takes it (the stub restart deletes it as seed.ts does): wired; again: the same secret, not a new one
    r = run(env, "wire_office")
    assert r.returncode == 0 and "into its vault" in r.stderr and not seed.exists()
    assert kv(env["office_env"])["ONLYOFFICE_JWT_SECRET"] == vals["ONLYOFFICE_JWT_SECRET"]


def test_onlyoffice_may_reach_nextcloud_and_the_relay_only(env):
    (env["tmp"] / "data" / "onlyoffice").mkdir(parents=True)
    rel = env["tmp"] / "rel"
    rel.mkdir()
    r = run(env, f"write_onlyoffice_config {rel}")
    assert r.returncode == 0, r.stderr
    conf = json.loads((env["tmp"] / "data" / "onlyoffice" / "local-production-linux.json").read_text())
    co = conf["services"]["CoAuthoring"]
    allow = co["request-filtering-agent"]["allowIPAddressList"]
    nc = COMPOSE["services"]["nextcloud"]["networks"]["ds"]["ipv4_address"]
    relay = COMPOSE["services"]["coedit-relay"]["networks"]["ds"]["ipv4_address"]
    assert allow == [nc, relay]
    gateway = COMPOSE["networks"]["ds"]["ipam"]["config"][0]["gateway"]
    assert gateway not in allow
    assert co["request-filtering-agent"]["allowPrivateIPAddress"] is False


# --------------------------------------------------------------------------------------------- summary


def test_summary_names_files_never_secrets_and_checks_every_service(env):
    run(env, "ensure_env_keys")
    run(env, "ensure_desk_account")
    (env["stub"] / "valid_pw").write_text(APP_PW)
    r = run(env, "print_summary")
    out = r.stdout + r.stderr
    assert r.returncode == 0, r.stderr
    secrets = [ADMIN_PW, APP_TOKEN, APP_PW, *kv(env["office_env"]).values()]
    for s in secrets:
        if len(s) >= 20:
            assert s not in out
    assert f"{env['office_env']}  (NEXTCLOUD_ADMIN_PASSWORD)" in out and "(APP_TOKEN)" in out
    assert "https://office.example.test/" in out and "https://office.example.test:8443/" in out
    for svc in ("caddy", "forge-server", "nextcloud", "nextcloud-db", "redis", "onlyoffice", "desk-api", "coedit-relay"):
        assert re.search(rf"container {svc}\s+healthy", out), svc
    for check in ("ONLYOFFICE editor (api.js)", "co-editing callback (ONLYOFFICE -> Forge)", "relay closed to other Forge routes",
                  "Office tools (Desk)", "Office account sees /AI Workspace", "secrets in Forge's vault"):
        assert re.search(re.escape(check) + r"\s+ok", out), check
    assert "All checks passed." in out
    curls = (env["stub"] / "curl.log").read_text()
    assert "https://" not in curls and "--resolve" not in curls  # no TLS involved
    docker = (env["stub"] / "docker.log").read_text()
    assert "exec -T onlyoffice curl" in docker and "http://172.31.252.4:8789/coedit/callback/ced_0" in docker


def test_summary_reports_a_broken_callback(env):
    (env["stub"] / "callback_code").write_text("000")
    r = run(env, "print_summary")
    assert re.search(r"co-editing callback \(ONLYOFFICE -> Forge\)\s+FAILED \(HTTP 000, want 403\)", r.stdout)
    assert "Some checks failed" in r.stdout


def test_install_and_update_wire_everything_in_order():
    s = OFFICE.read_text()
    inst = s[s.index("cmd_install() {"):s.index("apply_release() {")]
    order = [inst.index(x) for x in ("write_env_files", "write_onlyoffice_config", "configure_nextcloud", "wire_office", "print_summary")]
    assert order == sorted(order)
    upd = s[s.index("apply_release() {"):s.index("cmd_update() {")]
    assert "ensure_env_keys" in upd and upd.index("configure_nextcloud") < upd.index("wire_office")
    assert "print_access" not in s and "admin password: $pw" not in s and "app token (paste it at sign-in): $token" not in s


# --------------------------------------------------------------------------------------------- uninstall


def installed(env):
    t = env["tmp"]
    rel = t / "opt" / "releases" / "1.0"
    rel.mkdir(parents=True)
    (rel / "compose.yaml").write_text("services: {}\n")
    (t / "opt" / "current").symlink_to(rel)
    (t / "sbin-forge-office").symlink_to(rel / "forge-office.sh")
    (t / "data" / "nextcloud").mkdir(parents=True)


def test_uninstall_asks_first_and_refuses_without_a_terminal(env):
    installed(env)
    r = run(env, "cmd_uninstall")
    assert r.returncode != 0 and "--yes" in r.stderr
    assert (env["tmp"] / "opt").exists() and (env["stub"] / "docker.log").read_text() == ""


def test_uninstall_yes_removes_the_stack_and_keeps_data(env):
    installed(env)
    r = run(env, "cmd_uninstall --yes")
    assert r.returncode == 0, r.stderr
    docker = (env["stub"] / "docker.log").read_text()
    assert "down --remove-orphans" in docker and "rm -f t1 t2" in docker and "network rm forge" in docker
    assert "image rm -f forge-office-server:1.0" in docker and "image rm -f forge-office-desk:1.0" in docker
    assert "ubuntu:24.04" not in docker.split("image ls")[1]
    t = env["tmp"]
    assert not (t / "opt").exists() and not (t / "sbin-forge-office").is_symlink()
    assert (t / "data" / "nextcloud").exists() and env["office_env"].exists() and env["fdata"].exists()


def test_uninstall_purge_removes_data_and_settings(env):
    installed(env)
    r = run(env, "cmd_uninstall --purge --yes")
    assert r.returncode == 0, r.stderr
    t = env["tmp"]
    assert not (t / "data").exists() and not env["etc"].exists() and not env["fdata"].exists()
    r = run(env, "cmd_uninstall --bogus")
    assert r.returncode != 0 and "unknown option" in r.stderr


# --------------------------------------------------------------------------------------------- the Mac builder


def test_both_builders_ship_the_same_images_and_pins():
    sh, ps = BUILDER.read_text(), PS_BUILDER.read_text()
    for var, psname in (("CADDY", "Caddy"), ("POSTGRES", "Postgres"), ("REDIS", "Redis"), ("NEXTCLOUD", "Nextcloud"),
                        ("ONLYOFFICE", "Onlyoffice")):
        a = re.search(rf"^{var}_IMAGE='([^']+)'", sh, re.M).group(1)
        b = re.search(rf"\${psname}Image = '([^']+)'", ps).group(1)
        assert a == b and re.search(r"@sha256:[0-9a-f]{64}$", a), var
    for text in (sh, ps):
        assert "desk-api.Dockerfile" in text and "forge-office-desk:" in text and "Caddyfile.coedit" in text
    # every image compose.yaml runs is built or pulled by both
    names = {re.match(r"forge-office-([a-z]+):", s["image"]).group(1) for s in COMPOSE["services"].values()}
    names.add("workspace")
    for n in names:
        assert f"forge-office-{n}:" in sh or f'"{n}=' in sh, n
        assert f"name = '{n}'" in ps or f"{n} = $" in ps, n
    assert "--platform \"$PLATFORM\"" in sh and "PLATFORM=linux/amd64" in sh and "buildx build" in sh


def test_builder_avoids_bash4_only_syntax():
    code = "\n".join(line for line in BUILDER.read_text().splitlines() if not line.lstrip().startswith("#"))
    for bad in ("declare -A", "mapfile", "readarray", ",,}", "^^}", "|&", "&>>", "coproc"):
        assert bad not in code, bad
    assert not re.search(r"\$\{[A-Za-z_]+\[@\]:", code)


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed (runs in CI)")
def test_shellcheck_builder_and_installer():
    r = subprocess.run(["shellcheck", str(BUILDER), str(OFFICE)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def _tgz(app: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = f"<info><version>1.2.3</version><id>{app}</id></info>".encode()
        ti = tarfile.TarInfo(f"{app}/appinfo/info.xml")
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.skipif(not (shutil.which("sha256sum") and shutil.which("ssh-keygen")), reason="needs sha256sum and ssh-keygen")
def test_mac_builder_makes_a_bundle_the_server_accepts(tmp_path):
    stub = tmp_path / "stub"
    stub.mkdir()
    files = tmp_path / "files"
    files.mkdir()
    for app in ("onlyoffice", "external"):
        (files / f"{app}.tar.gz").write_bytes(_tgz(app))
    stanzas = []
    for pkg in ("containerd.io", "docker-ce", "docker-ce-cli", "docker-buildx-plugin", "docker-compose-plugin"):
        for ver in ("5:27.9.0-1~ubuntu.24.04~noble", "5:28.10.1-1~ubuntu.24.04~noble", "5:28.2.0-1~ubuntu.24.04~noble"):
            name = f"{pkg}_{ver.split(':')[1]}_amd64.deb"
            body = f"deb {pkg} {ver}".encode()
            (files / name).write_bytes(body)
            stanzas.append(f"Package: {pkg}\nVersion: {ver}\nArchitecture: amd64\nFilename: pool/stable/amd64/{name}\n"
                           f"SHA256: {hashlib.sha256(body).hexdigest()}\n")
    (files / "Packages").write_text("\n".join(stanzas))
    (stub / "docker").write_text(r"""#!/bin/bash
echo "$*" >> "$STUB_DIR/docker.log"
case "$*" in
  info*|pull*|tag*) : ;;
  save*) printf 'image %s' "$2" ;;
  "image inspect -f {{.Id}}"*) echo sha256:0123 ;;
  "image inspect"*) printf 'PATH=/usr/bin\nNEXTCLOUD_VERSION=35.0.4\n' ;;
  run*) case "$*" in *APP_ID=onlyoffice*) echo "9.1.0 https://store.test/onlyoffice.tar.gz" ;;
                     *APP_ID=external*) echo "6.0.0 https://store.test/external.tar.gz" ;; esac ;;
  *) echo "unexpected docker $*" >&2; exit 1 ;;
esac
""")
    (stub / "curl").write_text(r"""#!/bin/bash
out=""; url=""
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift ;; -*) ;; *) url=$1 ;; esac; shift; done
echo "$url" >> "$STUB_DIR/curl.log"
cp "$FILES/$(basename "$url")" "$out" 2>/dev/null || { [ "$(basename "$url")" = apps.json ] && echo '[]' > "$out"; }
""")
    for f in ("docker", "curl"):
        (stub / f).chmod(0o755)
    out = tmp_path / "out"
    environ = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}", "STUB_DIR": str(stub), "FILES": str(files),
               "FO_DOCKER_DEBS_BASE": "https://debs.test", "FO_APP_STORE": "https://store.test/api"}
    r = subprocess.run(["bash", str(BUILDER), "--skip-build", "--out", str(out), "--version", "9.9.9"],
                       capture_output=True, text=True, env=environ, timeout=120)
    assert r.returncode == 0, r.stderr
    b = out / "forge-office-9.9.9"
    imgs = sorted(p.name for p in (b / "images").iterdir())
    assert imgs == sorted(f"{n}.tar.gz" for n in ("server", "workspace", "desk", "caddy", "postgres", "redis", "nextcloud", "onlyoffice"))
    debs = sorted(p.name for p in (b / "debs").iterdir())
    assert len(debs) == 5 and all("28.10.1" in d for d in debs)  # the newest by version order, not by text
    assert (b / "caddy" / "Caddyfile.coedit").exists() and os.access(b / "forge-office.sh", os.X_OK)
    assert "forge-office-desk:9.9.9" in (b / "compose.yaml").read_text() and "__VERSION__" not in (b / "compose.yaml").read_text()
    m = json.loads((b / "manifest.json").read_text())
    assert len(m["images"]) == 8 and m["components"]["nextcloud_apps"]["onlyoffice"]["version"] == "9.1.0"
    assert (b / "onlyoffice-plugins" / "forge-ai" / "settings.js").read_text().strip().endswith('window.FORGE_BASE = "";')
    # the server's own verification accepts it as a test bundle (and checks every file)
    body = OFFICE.read_text().replace('main "$@"\n', "")
    h = tmp_path / "v.sh"
    h.write_text(body + f"\nETC={tmp_path}/etc; SIGNERS={tmp_path}/etc/allowed_signers\nverify_bundle {b} 1\n")
    v = subprocess.run(["bash", str(h)], capture_output=True, text=True)
    assert v.returncode == 0 and "Bundle 9.9.9 verified" in v.stderr, v.stderr
    sig = out / "forge-office-9.9.9.test_allowed_signers"
    assert sig.exists() and (b / "SHA256SUMS.sig").exists()

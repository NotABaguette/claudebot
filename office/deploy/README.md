# Forge Office deployment: the one package (U1)

The offline bundle and its images, from `docs/office/PLAN.md` revision 4, R4.2 and R4.6. U2 (server updater) and
U3 (Windows script and air-gap test) consume what is here.

```
office/VERSION                         release version (images are tagged with it)
office/deploy/
  compose.yaml                         the stack: caddy, forge-server, desk-api, desk-worker, desk-recalc, postgres
  caddy/Caddyfile                      the one HTTPS address
  images/forge-server.Dockerfile       Node 22, built server + web app, Docker CLI      (context: server/)
  images/desk.Dockerfile               Python 3.12 + desk (uv.lock), LibreOffice, fonts (context: office/desk/)
  images/support/                      forge-healthcheck.mjs, desk_stub.py (named build context "support")
  bundle/Build-Bundle.ps1              builds forge-office-<version>/ (Windows PowerShell 5.1, PowerShell 7)
  bundle/manifest.schema.json          manifest.json format (forge-office-bundle/1)
  bundle/verify_bundle.py              verifier, standard library only (also shipped in the bundle's bin/)
  bundle/Verify-Bundle.ps1             the same checks for a Windows PC without Python (U3)
  RUNBOOK.md                           operator runbook template, copied into every bundle
  tests/                               pytest (verifier, schema, compose rules), CI probe and air-gap scripts
.github/workflows/office-bundle.yml    CI: checks, the team-machine probe, build + verify + tamper + air-gap
```

The team-machine image `forge-workspace` is built from `server/deploy/workspace.Dockerfile` unchanged.

## Build a bundle

```
pwsh office/deploy/bundle/Build-Bundle.ps1 -OutDir /mnt/bundles                      # test bundle
.\office\deploy\bundle\Build-Bundle.ps1 -SigningKey C:\keys\release -Release -OutDir D:\bundles
```

Needs Docker with BuildKit (Docker Desktop on Windows), `ssh-keygen`, `git`, and internet access at build time: it
runs `npm ci` and `uv sync --frozen` inside the image builds, pulls `postgres:16-bookworm` and `caddy:2.10-alpine`
(retagged `forge-office-postgres:<version>` and `forge-office-caddy:<version>`, upstream digest recorded in the
manifest), and downloads the Docker packages unless `-SkipDockerDebs` (or `-DockerDebDir` with your own .debs).

Bundle layout:

```
forge-office-<version>/
  manifest.json            version, commit, build time, target, signing, images (ref, id, size, sha256, parts),
                           every file's size and SHA-256, Alembic head, Forge migration head, disk needed,
                           update_from.min_version, component versions, Docker packages
  manifest.json.sig        ssh-keygen -Y sign, namespace forge-office-bundle
  images/<name>.tar.partNNN    docker save output cut into 256 MB parts (cat the parts | docker load)
  compose.yaml             the version written into every tag; no variables left for it
  caddy/Caddyfile
  bin/                     verify_bundle.py, manifest.schema.json, forge-office-update + selfcheck.py once U2
                           exists (until then bin/README.txt says so)
  docker/                  containerd.io, docker-ce, docker-ce-cli, buildx and compose plugin .debs (Ubuntu 24.04 amd64)
  RUNBOOK.md, CHANGELOG.md
```

`<OutDir>/forge-office-<version>.allowed_signers` (outside the bundle) is the allowed-signers line for the key that
signed it.

### Signing

- **Release.** `-SigningKey <ed25519 private key> -Release`. In CI the key comes from the repository secret
  `FORGE_OFFICE_SIGNING_KEY` (the OpenSSH private key text); principal `forge-office-release`. The server pins the
  public key at first install (U2) and the Windows script keeps its own copy (U3). Only such a bundle says
  `signing.status: release`.
- **Test.** Without a key, Build-Bundle makes an ephemeral key, signs with it, and writes
  `signing.status: unsigned-test`, principal `forge-office-test`. `verify_bundle.py --require-release` and an
  installer refuse it. CI builds are test bundles until the secret exists. Never present one as release-signed.

Verify: `python3 bin/verify_bundle.py forge-office-<v> --allowed-signers /etc/forge-office/allowed_signers
--require-release` (exit 0 verified, 1 not, 2 usage). The trust anchor must come from outside the bundle; the
verifier refuses an allowed-signers file inside it.

## forge-server in a container (the first task of U1)

**Design.** `forge-server` runs from its image with:

1. **The host's Docker socket** mounted at `/var/run/docker.sock`, and the Docker CLI in the image. Forge's
   `DockerRuntime` (`server/src/machine.ts`) shells out to `docker`, so it talks to the host daemon unchanged.
2. **`/srv/forge` bind-mounted at the same path** (`/srv/forge:/srv/forge`, `FORGE_DATA_DIR=/srv/forge`). Forge
   hands the daemon host paths as bind-mount sources for every team machine (`/srv/forge/teams/<slug>:/workspace`,
   the brain's stores under `/mnt/memory`, `/srv/forge/agent-bin:/opt/forge/bin:ro`). The daemon resolves them on
   the host; because the paths are identical inside and outside, what Forge writes is what the team machine sees
   and the reverse.
3. **uid 0 inside the container; no docker group id needed.** Access to the socket is root on the host whatever
   the uid, so a non-root user (with `group_add: [<docker gid>]`) would add no isolation, and it would break
   Forge's file tools: team machines run as root and create root-owned files under `/srv/forge/teams` and the
   brain, which Forge must later edit. This matches today's `forge.service` (`User=root`). The container drops
   every capability except `CHOWN`, `DAC_OVERRIDE`, `FOWNER` and sets `no-new-privileges`. All other services run
   non-root (desk 10010, postgres 999, caddy 10020).
4. **Host network** for forge-server (and therefore caddy). At boot Forge creates the `forge` bridge network and
   binds its internal listener (model proxy, MCP hub, egress proxy, port 8788) to that network's **gateway
   address**, which team machines reach; previews connect to a team machine's container address. On a compose
   bridge network the gateway address is not local to the container, so `listen()` fails (EADDRNOTAVAIL) and Forge
   would not start. With `network_mode: host` both work with Forge's code as it is. Forge listens on
   127.0.0.1:8787 and Caddy (also host network) proxies 443 to it. desk-api publishes `127.0.0.1:8790` and
   forge-server resolves `desk-api` to 127.0.0.1 (`extra_hosts`), so `FORGE_DESK_URL=http://desk-api:8790` holds.

**How CI proves it** (job "forge-server drives a team machine through the host socket", and again inside the
air-gap run with the images loaded from the bundle): forge-server is started from `compose.yaml`; it must reach
healthy (so `ensureNetwork` and the gateway listener worked); then `tests/ci/probe-team-machine.mjs` runs inside the
forge-server container and uses Forge's own `DockerRuntime` from `dist/machine.js` to create a team machine, exec in
it, read a memory mount, see the staged agent binary, write `/workspace/u1-probe.txt` and read it back at
`/srv/forge/teams/<slug>/` from forge-server, run a command through `spawnIn` (the agent-run path), reach Forge's
internal listener on the gateway from the team machine, and reach a server started in the team machine through
`previewTarget`. From the runner, the job checks the team machine's mount sources are host paths under
`/srv/forge` and reads the file the team machine wrote. Outcome: reported by the coordinator from that CI run.

**If it fails**, R4.2's fallback stays available: Forge as a prebuilt tarball under the existing `forge.service`,
still delivered in the bundle. **Cleaner later option** (needs a small Forge change, not part of U1): an
environment variable for the internal listener's bind address and the address advertised to team machines (for
example `FORGE_INTERNAL_HOST=0.0.0.0`, `FORGE_INTERNAL_ADVERTISE=forge-server`), with forge-server joined to the
`forge` network; then forge-server and caddy could leave the host network.

## Host layout (contract for U2)

| Path | Owner | Mode | Used by |
|---|---|---|---|
| `/srv/forge` | root | 755 | forge-server (same path), team machines |
| `/srv/forge/config/forge.env` | root | 600 | settings Forge writes from the app (`FORGE_ENV_FILE`) |
| `/srv/forge-office/pg` | 999:999 | 700 | postgres data |
| `/srv/forge-office/library`, `evidence`, `logs/desk` | 10010:10010 | 750 | desk-api, desk-worker, desk-recalc |
| `/srv/forge-office/caddy` | 10020:10020 | 700 | Caddy's internal CA and certificates |
| `/srv/forge-office/backups` | root | 700 | U2 |
| `/etc/forge-office/office.env` | root | 600 | `docker compose --env-file` and forge-server's `env_file` |
| `/etc/forge-office/tls/` | root | 755 | optional company certificate (`FORGE_OFFICE_TLS="<cert> <key>"`) |

`tests/ci/prepare-host.sh` creates exactly this. Compose is always run as
`docker compose --project-name forge-office --env-file /etc/forge-office/office.env -f <release>/compose.yaml`.

`office.env` keys: `FORGE_OFFICE_SITE` (host name or IP), `FORGE_OFFICE_TLS` (`internal` or the certificate pair),
`FORGE_PUBLIC_URL` (`https://<site>`), `APP_TOKEN` (24+ characters), `POSTGRES_PASSWORD`, `DESK_APP_DB_PASSWORD`,
`DESK_WORKER_DB_PASSWORD`, `OFFICE_MODEL_BASE_URL`, `OFFICE_MODEL_API_KEY`, and Forge's model settings
(`MODEL_BASE_URL`, `MODEL_API_KEY`, `MODEL_FAST`/`BUILD`/`DEEP`). forge-server receives the whole file (it is
root-equivalent anyway); every other service receives only the variables compose names for it.
`tests/airgap/office.env.ci` is a throwaway example.

Networks: `office-db` (internal: postgres, all desk services; no route out), `office-front` (desk-api's published
loopback port), `office-egress` (desk-worker to the model gateway). desk-recalc, which opens workbooks with
LibreOffice, is on `office-db` only.

## What is a stub until later packages land

- **desk-api, desk-worker, desk-recalc** run `images/support/desk_stub.py`: desk-api answers `/health` and refuses
  `/api/*` with 503; the workers idle with a heartbeat. Their healthchecks prove the image starts as its user with
  the locked environment (`import desk`), and for recalc that LibreOffice and the Vazirmatn, Noto Naskh Arabic and
  Noto Sans Arabic fonts are present. When A1a and the workers exist, replace the three `command:` lines (and the
  healthchecks) with the real entry points.
- **`bin/forge-office-update`** is U2's; Build-Bundle includes it from `office/deploy/server/` once it exists.
- **`FORGE_OFFLINE=1`** is set for forge-server; F13 implements what it turns off. The air-gap job counts every
  outbound attempt from the stack and fails on any (workflow input `egress_must_be_zero` can relax it).
- **Migrations** are not run by anything here: U2 runs Alembic to `manifest.migrations.alembic_head`; Forge applies
  its own SQL migrations at start.

## CI (`.github/workflows/office-bundle.yml`)

Runs on pushes to `claude/lucid-davinci-oc9mhf` touching `office/deploy/**`, `office/VERSION`, `server/**`,
`office/desk/**` (and the workflow), and by hand (`workflow_dispatch`: Docker packages on/off, upload the whole
bundle, strict egress).

| Job | What it proves |
|---|---|
| `Office bundle: checks (shellcheck, pytest, PSScriptAnalyzer, compose config)` | scripts lint clean; verifier, schema and compose rules; compose parses |
| `Office bundle: forge-server drives a team machine through the host socket (first task)` | the design above, on a real daemon |
| `Office bundle: build, verify, tamper check, air-gapped install` | Build-Bundle under pwsh; both verifiers and the full JSON Schema pass; a test bundle fails `--require-release`; no image names a registry in the rendered compose; one changed byte in a part, compose.yaml, manifest.json or the signature is caught by both verifiers; then a wiped daemon whose registry access goes to a dead proxy loads the parts, `compose up` reaches healthy for all six services, HTTPS through Caddy serves the web app, the team-machine probe passes with the bundle's images, and the egress counter is read |

Locally (no Docker needed): `uv run --no-project --with jsonschema --with pytest --with pyyaml pytest office/deploy/tests -q`
and `shellcheck -x office/deploy/tests/**/*.sh`.

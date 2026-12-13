#!/usr/bin/env bash
# Forge server installer for a Linux VPS (Ubuntu/Debian). Run from a checkout of the repo:
#   sudo bash server/deploy/install.sh                      # HTTPS via Tailscale (set up yourself) or later
#   sudo FORGE_DOMAIN=forge.example.com bash server/deploy/install.sh   # HTTPS via Caddy + Let's Encrypt
#   sudo FORGE_DOMAIN=auto bash server/deploy/install.sh               # no domain: https://<public-ip>.sslip.io
# Optional: ANTHROPIC_API_KEY, APP_TOKEN and UPDATE_TOKEN in the environment (unattended installs, e.g. cloud-init).
# Re-running it upgrades in place and keeps your data, tokens, key and domain. forge-updater re-runs it with
# FORGE_UPDATE=1 when you ask it to update (see docs/SETUP.md, "Updating the server").
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
[ "$(uname -s)" = "Linux" ] || { echo "This installer is for Linux. On a Mac see docs/SETUP.md (local runtime)."; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/forge/server
ENV_FILE=/etc/forge/forge.env
DATA=${FORGE_DATA_DIR:-/srv/forge}
INSTALL_CONF=/etc/forge/install.conf
UPDATER_ENV=/etc/forge/updater.env
UPDATING=${FORGE_UPDATE:-}
# Keep the HTTPS address from the first install unless a new one is given.
if [ -z "${FORGE_DOMAIN:-}" ] && [ -f "$INSTALL_CONF" ]; then
  FORGE_DOMAIN=$(sed -n 's/^FORGE_DOMAIN=//p' "$INSTALL_CONF" | head -1)
fi

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
# shellcheck source-path=SCRIPTDIR source=lib/health.sh
. "$SRC/deploy/lib/health.sh"
# Exit code for "Forge is installed and healthy, but an optional part (the team machine image) failed": the
# updater keeps the release instead of rolling back, and the next update retries that part.
EX_PARTIAL=75
TMPD=$(mktemp -d)
trap 'rm -rf "$TMPD"' EXIT
# Earlier versions of this script added Caddy's own apt repo, whose signing key no longer verifies and
# breaks apt-get update. Ubuntu's caddy package is used instead.
rm -f /etc/apt/sources.list.d/caddy-stable.list /usr/share/keyrings/caddy-stable-archive-keyring.gpg
# Fresh cloud images run apt at first boot: wait for its lock instead of failing.
[ -d /etc/apt/apt.conf.d ] && echo 'DPkg::Lock::Timeout "900";' > /etc/apt/apt.conf.d/99forge-lock-wait

say "Docker"
if ! command -v docker >/dev/null 2>&1; then
  # Pin with FORGE_DOCKER_SH_SHA256 (the hash is logged on every install); then run the downloaded file.
  fetch_verified https://get.docker.com "$TMPD/get-docker.sh" "${FORGE_DOCKER_SH_SHA256:-}"
  sh "$TMPD/get-docker.sh"
fi
systemctl enable --now docker

say "Node.js 22"
if ! command -v node >/dev/null 2>&1 || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 22 ]; then
  fetch_verified https://deb.nodesource.com/setup_22.x "$TMPD/nodesource.sh" "${FORGE_NODESOURCE_SH_SHA256:-}"
  bash "$TMPD/nodesource.sh"
  apt-get install -y nodejs
fi
apt-get install -y --no-install-recommends build-essential python3 tmux >/dev/null

say "Forge server -> $APP"
mkdir -p "$APP" "$DATA" /etc/forge
rm -rf "$APP/web" # the web app is rebuilt from source; no stale files
cp -r "$SRC/src" "$SRC/migrations" "$SRC/scripts" "$SRC/deploy" "$SRC/web" "$SRC/package.json" "$SRC/package-lock.json" "$SRC/tsconfig.json" "$SRC/tsconfig.build.json" "$APP/"
cd "$APP"
npm ci --no-audit --no-fund
npm run build

say "Config ($ENV_FILE)"
if [ ! -f "$ENV_FILE" ]; then
  umask 077
  KEY="${ANTHROPIC_API_KEY:-}"
  if [ -z "$KEY" ] && [ -t 0 ]; then
    read -r -s -p "Anthropic API key (sk-ant-...; Enter to add later): " KEY; echo
  fi
  cat > "$ENV_FILE" <<CONF
# Forge server config. Restart after editing: systemctl restart forge
ANTHROPIC_API_KEY=$KEY
APP_TOKEN=${APP_TOKEN:-$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=')}
FORGE_DATA_DIR=$DATA
FORGE_RUNTIME=docker
FORGE_HOST=127.0.0.1
FORGE_PORT=8787
# Per-team machine limits (optional)
FORGE_TEAM_MEMORY=4g
FORGE_TEAM_CPUS=2
RUN_BUDGET_USD=2
# Push notifications (optional): APNS_KEY_P8, APNS_KEY_ID, APNS_TEAM_ID, APNS_BUNDLE_ID, APNS_SANDBOX=true
# Private repos (optional): GITHUB_TOKEN
CONF
fi
chmod 600 "$ENV_FILE"

# Web search (deploy/websearch): its keys live in their own file; the server reads where to find it from forge.env.
WEB_ENV=/etc/forge/websearch.env
if [ ! -f "$WEB_ENV" ]; then
  umask 077
  printf 'SEARXNG_SECRET=%s\nCRAWL4AI_API_TOKEN=%s\n' "$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=')" "$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=')" > "$WEB_ENV"
fi
chmod 600 "$WEB_ENV"
mkdir -p /etc/forge/searxng
if [ ! -f /etc/forge/searxng/settings.yml ]; then
  cat > /etc/forge/searxng/settings.yml <<YML
# SearXNG for Forge: a private instance only the Forge server talks to (JSON results, no bot limiter).
# Its secret key comes from SEARXNG_SECRET in /etc/forge/websearch.env, so this file holds nothing private.
use_default_settings: true
server:
  limiter: false
  image_proxy: false
  bind_address: "0.0.0.0"
search:
  safe_search: 0
  formats:
    - html
    - json
YML
fi
chmod 755 /etc/forge/searxng
chmod 644 /etc/forge/searxng/settings.yml # the container's own user reads it
add_env() { grep -q "^$1=" "$ENV_FILE" || printf '%s=%s\n' "$1" "$2" >> "$ENV_FILE"; }
add_env FORGE_SEARXNG_URL http://127.0.0.1:8890
add_env FORGE_CRAWL4AI_URL http://127.0.0.1:11235
add_env CRAWL4AI_API_TOKEN "$(sed -n 's/^CRAWL4AI_API_TOKEN=//p' "$WEB_ENV")"

say "Firewall: no cloud metadata for containers; the web crawler stays on the public internet"
cp "$APP/deploy/forge-firewall.service" /etc/systemd/system/forge-firewall.service
systemctl daemon-reload
systemctl enable --now forge-firewall >/dev/null
systemctl restart forge-firewall

say "Updater (update this server from anywhere, no SSH)"
# The branch updates follow: FORGE_BRANCH if given, else the checkout's branch, else the remote's default
# branch (never a hard-coded name: the repo's default may not be "main").
forge_branch() { # forge_branch <repo-dir>
  local b="${FORGE_BRANCH:-}"
  [ -n "$b" ] || b=$(git -C "$1" symbolic-ref --quiet --short HEAD 2>/dev/null || true)
  [ -n "$b" ] || b=$(git -C "$1" ls-remote --symref origin HEAD 2>/dev/null | sed -n 's|^ref: refs/heads/\([^[:space:]]*\)[[:space:]]*HEAD$|\1|p' | head -1)
  printf '%s\n' "${b:-main}"
}
REPO_DIR="$(cd "$SRC/.." && pwd)"
if git -C "$REPO_DIR" rev-parse --git-dir >/dev/null 2>&1; then
  if [ ! -f "$UPDATER_ENV" ]; then
    umask 077
    cat > "$UPDATER_ENV" <<CONF
# forge-updater config. Its token is separate from the app's token.
UPDATE_TOKEN=${UPDATE_TOKEN:-$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=')}
FORGE_SRC=$REPO_DIR
FORGE_REPO=$(git -C "$REPO_DIR" remote get-url origin)
FORGE_BRANCH=$(forge_branch "$REPO_DIR")
CONF
    NEW_UPDATER=1
  fi
  chmod 600 "$UPDATER_ENV"
  cp "$APP/deploy/forge-updater.service" /etc/systemd/system/forge-updater.service
  systemctl daemon-reload
  systemctl enable forge-updater >/dev/null
  # While it runs an update it is the caller of this script: it restarts itself when its code changed.
  systemctl is-active --quiet forge-updater || systemctl start forge-updater
else
  echo "Not a git checkout ($REPO_DIR): skipping forge-updater."
fi

say "Service"
cp "$APP/deploy/forge.service" /etc/systemd/system/forge.service
systemctl daemon-reload
systemctl enable forge >/dev/null
systemctl restart forge
# The check that counts: Forge on loopback, plain HTTP. No certificate, DNS or proxy involved.
if ! wait_local_health; then
  systemctl --no-pager --lines=30 status forge || true
  echo "Forge did not start. See: journalctl -u forge -n 100"
  exit 1
fi

URL=""
if [ "${FORGE_DOMAIN:-}" = "auto" ]; then
  IP=$(curl -fs -m 5 http://169.254.169.254/hetzner/v1/metadata/public-ipv4 || curl -fs -m 5 http://169.254.169.254/latest/meta-data/public-ipv4 || curl -fs -4 -m 10 https://ifconfig.me || true)
  [[ "$IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Couldn't find this server's public IPv4; set FORGE_DOMAIN yourself."; exit 1; }
  FORGE_DOMAIN="${IP//./-}.sslip.io"
fi
if [ -n "${FORGE_DOMAIN:-}" ]; then
  printf 'FORGE_DOMAIN=%s\n' "$FORGE_DOMAIN" > "$INSTALL_CONF"
  chmod 600 "$INSTALL_CONF"
fi
if [ -n "${FORGE_DOMAIN:-}" ]; then
  say "HTTPS with Caddy for $FORGE_DOMAIN"
  if ! command -v caddy >/dev/null 2>&1; then
    # Ubuntu's own (signed) package. Caddy's third-party apt repo is no longer used: its key stopped verifying,
    # which also broke every later apt-get update.
    apt-get update -q >/dev/null
    apt-get install -y -q caddy >/dev/null
  fi
  # Previews of the bots' dev servers get their own address, so their code never runs on the app's origin.
  # sslip.io names resolve for every prefix; with your own domain, add a DNS record for preview.<domain>
  # and set FORGE_PREVIEW_HOST yourself.
  if [[ "$FORGE_DOMAIN" == *.sslip.io ]] && ! grep -q '^FORGE_PREVIEW_HOST=' "$ENV_FILE"; then
    printf 'FORGE_PREVIEW_HOST=preview.%s\n' "$FORGE_DOMAIN" >> "$ENV_FILE"
    systemctl restart forge
  fi
  PREVIEW_HOST=$(sed -n 's/^FORGE_PREVIEW_HOST=//p' "$ENV_FILE" | tail -1)
  mkdir -p /etc/caddy
  sed "s/forge.example.com/$FORGE_DOMAIN/" "$APP/deploy/Caddyfile.example" > /etc/caddy/Caddyfile
  if [ -n "$PREVIEW_HOST" ]; then
    cat >> /etc/caddy/Caddyfile <<CADDY

# bot previews: only /preview/* is served here (the Forge server refuses everything else on this address)
$PREVIEW_HOST {
	request_body {
		max_size 20MB
	}
	reverse_proxy 127.0.0.1:8787 {
		flush_interval -1
	}
}
CADDY
  fi
  systemctl enable caddy >/dev/null 2>&1 || true
  systemctl reload caddy || systemctl restart caddy
  URL="https://$FORGE_DOMAIN"
  check_public_https "$URL" # informative: never fails the install or starts a rollback
elif command -v tailscale >/dev/null 2>&1; then
  say "HTTPS with Tailscale"
  tailscale serve --bg 8787 >/dev/null 2>&1 || true
  tailscale serve --bg --set-path /_update http://127.0.0.1:8796 >/dev/null 2>&1 || true
  NAME=$(tailscale status --json 2>/dev/null | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{try{console.log(JSON.parse(s).Self.DNSName.replace(/\.$/,""))}catch{}})')
  [ -n "$NAME" ] && URL="https://$NAME"
fi

if [ -n "$URL" ] && [ -n "$UPDATING" ]; then
  node "$APP/scripts/pair.mjs" "$URL" >/dev/null   # the pairing link is unchanged; keep it out of update logs
  systemctl restart forge
  wait_local_health || exit 1
  echo "Updated. Server: $URL"
elif [ -n "$URL" ]; then
  node "$APP/scripts/pair.mjs" "$URL"
  systemctl restart forge   # picks up FORGE_PUBLIC_URL
  wait_local_health || exit 1
  if [ -n "${NEW_UPDATER:-}" ] && [ -z "${UPDATE_TOKEN:-}" ]; then
    echo "Updater token (keep it private; updates this server: node server/scripts/update.mjs $URL):"
    sed -n 's/^UPDATE_TOKEN=//p' "$UPDATER_ENV"
  fi
else
  echo
  echo "Server is running on 127.0.0.1:8787. The app needs HTTPS in front of it:"
  echo "  - with a domain:   sudo FORGE_DOMAIN=forge.example.com bash $SRC/deploy/install.sh"
  echo "  - with Tailscale:  install Tailscale, then re-run this script"
  echo "Then print the pairing link: sudo node $APP/scripts/pair.mjs https://<that address>"
fi
say "Web search (SearXNG + Crawl4AI)"
# Optional: if it fails (an image pull hiccup), bots read pages with a plain download until an update retries.
if ! docker compose version >/dev/null 2>&1; then
  apt-get install -y -q docker-compose-plugin >/dev/null 2>&1 || apt-get install -y -q docker-compose-v2 >/dev/null 2>&1 || true
fi
WEB_COMPOSE=(docker compose -p forge-web -f "$APP/deploy/websearch/compose.yaml" --env-file "$WEB_ENV")
if "${WEB_COMPOSE[@]}" pull -q && "${WEB_COMPOSE[@]}" up -d --remove-orphans; then
  echo "Web search is running (127.0.0.1:8890 search, 127.0.0.1:11235 page reader)."
else
  echo "Web search didn't start; it will be retried on the next update."
fi

# Built last: the server, the updater and HTTPS are already up, so if this fails (a package mirror hiccup)
# the server stays reachable and an update can retry it.
say "Team machine image (forge-workspace)"
IMAGE_OK=""
for i in 1 2 3; do
  if docker build -t forge-workspace:latest -f "$APP/deploy/workspace.Dockerfile" "$APP/deploy"; then IMAGE_OK=1; break; fi
  echo "Image build failed (try $i); retrying in 60s"
  sleep 60
done
# Forge itself is installed and healthy by now: a failed image is reported with its own exit code, so the
# updater keeps this release (no rollback) and the next install or update builds the image again.
[ -n "$IMAGE_OK" ] || { echo "The team machine image failed to build. Forge is running; run the install (or an update) again to retry the image."; exit "$EX_PARTIAL"; }

grep -qE '^(ANTHROPIC|MODEL)_API_KEY=.+' "$ENV_FILE" || echo "No model API key yet: add it in the app (Settings → Model provider), or in $ENV_FILE and run: systemctl restart forge"

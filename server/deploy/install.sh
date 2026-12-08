#!/usr/bin/env bash
# Forge server installer for a Linux VPS (Ubuntu/Debian). Run from a checkout of the repo:
#   sudo bash server/deploy/install.sh                      # HTTPS via Tailscale (set up yourself) or later
#   sudo FORGE_DOMAIN=forge.example.com bash server/deploy/install.sh   # HTTPS via Caddy + Let's Encrypt
#   sudo FORGE_DOMAIN=auto bash server/deploy/install.sh               # no domain: https://<public-ip>.sslip.io
# Optional: ANTHROPIC_API_KEY and APP_TOKEN in the environment (unattended installs, e.g. cloud-init).
# Re-running it upgrades in place and keeps your data, token and key.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }
[ "$(uname -s)" = "Linux" ] || { echo "This installer is for Linux. On a Mac see docs/SETUP.md (local runtime)."; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/forge/server
ENV_FILE=/etc/forge/forge.env
DATA=${FORGE_DATA_DIR:-/srv/forge}

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

say "Docker"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

say "Node.js 22"
if ! command -v node >/dev/null 2>&1 || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 22 ]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
  apt-get install -y nodejs
fi
apt-get install -y --no-install-recommends build-essential python3 tmux >/dev/null

say "Forge server -> $APP"
mkdir -p "$APP" "$DATA" /etc/forge
cp -r "$SRC/src" "$SRC/migrations" "$SRC/scripts" "$SRC/deploy" "$SRC/package.json" "$SRC/package-lock.json" "$SRC/tsconfig.json" "$SRC/tsconfig.build.json" "$APP/"
cd "$APP"
npm ci --no-audit --no-fund
npm run build

say "Team machine image (forge-workspace)"
docker build -t forge-workspace:latest -f "$APP/deploy/workspace.Dockerfile" "$APP/deploy"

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

say "Firewall: team machines can't reach cloud metadata"
cp "$APP/deploy/forge-firewall.service" /etc/systemd/system/forge-firewall.service
systemctl daemon-reload
systemctl enable --now forge-firewall >/dev/null
systemctl restart forge-firewall

say "Service"
cp "$APP/deploy/forge.service" /etc/systemd/system/forge.service
systemctl daemon-reload
systemctl enable forge >/dev/null
systemctl restart forge
sleep 2
systemctl --no-pager --lines=5 status forge || true

URL=""
if [ "${FORGE_DOMAIN:-}" = "auto" ]; then
  IP=$(curl -fs -m 5 http://169.254.169.254/hetzner/v1/metadata/public-ipv4 || curl -fs -m 5 http://169.254.169.254/latest/meta-data/public-ipv4 || curl -fs -4 -m 10 https://ifconfig.me || true)
  [[ "$IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Couldn't find this server's public IPv4; set FORGE_DOMAIN yourself."; exit 1; }
  FORGE_DOMAIN="${IP//./-}.sslip.io"
fi
if [ -n "${FORGE_DOMAIN:-}" ]; then
  say "HTTPS with Caddy for $FORGE_DOMAIN"
  if ! command -v caddy >/dev/null 2>&1; then
    apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl gpg >/dev/null
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update >/dev/null && apt-get install -y caddy >/dev/null
  fi
  sed "s/forge.example.com/$FORGE_DOMAIN/" "$APP/deploy/Caddyfile.example" > /etc/caddy/Caddyfile
  systemctl reload caddy || systemctl restart caddy
  URL="https://$FORGE_DOMAIN"
elif command -v tailscale >/dev/null 2>&1; then
  say "HTTPS with Tailscale"
  tailscale serve --bg 8787 >/dev/null 2>&1 || true
  NAME=$(tailscale status --json 2>/dev/null | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{try{console.log(JSON.parse(s).Self.DNSName.replace(/\.$/,""))}catch{}})')
  [ -n "$NAME" ] && URL="https://$NAME"
fi

if [ -n "$URL" ]; then
  node "$APP/scripts/pair.mjs" "$URL"
  systemctl restart forge   # picks up FORGE_PUBLIC_URL
else
  echo
  echo "Server is running on 127.0.0.1:8787. The app needs HTTPS in front of it:"
  echo "  - with a domain:   sudo FORGE_DOMAIN=forge.example.com bash $SRC/deploy/install.sh"
  echo "  - with Tailscale:  install Tailscale, then re-run this script"
  echo "Then print the pairing link: sudo node $APP/scripts/pair.mjs https://<that address>"
fi
grep -q '^ANTHROPIC_API_KEY=.\+' "$ENV_FILE" || echo "No Claude API key yet: add it in the app (Settings → Claude API key), or in $ENV_FILE and run: systemctl restart forge"

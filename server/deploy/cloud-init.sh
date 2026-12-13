#!/bin/bash
# First-boot installer for a fresh Ubuntu 24.04 cloud server (Hetzner user_data).
# scripts/hetzner.mjs fills in the __PLACEHOLDERS__. Progress: /var/log/forge-install.log
# If the install fails twice, port 80 serves a short status page (step names and the last lines of the log,
# with secrets redacted) so you can see what broke without SSH.
set -uo pipefail
LOG=/var/log/forge-install.log
exec > >(tee -a "$LOG") 2>&1
echo "forge install started $(date -Is)"
export DEBIAN_FRONTEND=noninteractive
# A fresh image runs its own apt updates at first boot: wait for the lock instead of failing.
echo 'DPkg::Lock::Timeout "900";' > /etc/apt/apt.conf.d/99forge-lock-wait

# An empty branch clones the repository's own default branch (no hard-coded "main").
BRANCH="__BRANCH__"
clone_forge() {
  if [ -n "$BRANCH" ]; then
    git clone --depth 1 --branch "$BRANCH" "__REPO__" /opt/forge/src
  else
    git clone --depth 1 "__REPO__" /opt/forge/src
  fi
}

install_forge() {
  apt-get update -q &&
    apt-get install -y -q git curl ca-certificates &&
    rm -rf /opt/forge/src &&
    clone_forge &&
    ANTHROPIC_API_KEY="__ANTHROPIC_API_KEY__" APP_TOKEN="__APP_TOKEN__" UPDATE_TOKEN="__UPDATE_TOKEN__" FORGE_DOMAIN="__DOMAIN__" \
      bash /opt/forge/src/server/deploy/install.sh
}

report_failure() {
  mkdir -p /var/lib/forge-status
  {
    echo "Forge install FAILED at $(date -Is)"
    echo
    echo "Steps reached:"
    grep -a '==>' "$LOG" | sed 's/\x1b\[[0-9;]*m//g'
    echo
    echo "Last lines of the log:"
    tail -n 40 "$LOG"
  } | sed -E 's/sk-ant-[A-Za-z0-9_-]+/sk-ant-[redacted]/g; s/[A-Za-z0-9_-]{32,}/[redacted]/g' > /var/lib/forge-status/index.html
  # If HTTPS already came up, the updater is reachable: leave it running so an update can fix the rest.
  if systemctl is-active --quiet caddy; then return; fi
  cd /var/lib/forge-status && setsid nohup python3 -m http.server 80 >/dev/null 2>&1 &
}

if install_forge; then
  echo "forge install finished $(date -Is)"
else
  echo "forge install failed; retrying in 30s"
  sleep 30
  if install_forge; then
    echo "forge install finished on retry $(date -Is)"
  else
    echo "forge install failed twice $(date -Is)"
    report_failure
    exit 1
  fi
fi

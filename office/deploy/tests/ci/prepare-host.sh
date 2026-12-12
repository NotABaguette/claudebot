#!/usr/bin/env bash
# The host layout compose.yaml expects, with the owners each container's user needs (run as root).
# CI uses it; U2's installer must create the same (office/deploy/README.md, "Host layout").
#   prepare-host.sh [ENV_FILE]     ENV_FILE is copied to /etc/forge-office/office.env (mode 600)
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

install -d -m 0755 -o root -g root /srv/forge /srv/forge/config
install -d -m 0755 -o root -g root /srv/forge-office /srv/forge-office/logs
install -d -m 0700 -o 999 -g 999 /srv/forge-office/pg
install -d -m 0750 -o 10010 -g 10010 /srv/forge-office/library /srv/forge-office/evidence /srv/forge-office/logs/desk
install -d -m 0700 -o 10020 -g 10020 /srv/forge-office/caddy
install -d -m 0700 -o root -g root /srv/forge-office/backups
install -d -m 0755 -o root -g root /etc/forge-office /etc/forge-office/tls
if [ $# -ge 1 ]; then
  install -m 0600 -o root -g root "$1" /etc/forge-office/office.env
fi
echo "host layout ready"

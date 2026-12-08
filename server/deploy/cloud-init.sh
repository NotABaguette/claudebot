#!/bin/bash
# First-boot installer for a fresh Ubuntu 24.04 cloud server (Hetzner user_data).
# scripts/hetzner.mjs fills in the __PLACEHOLDERS__. Progress: /var/log/forge-install.log
set -euo pipefail
exec > >(tee -a /var/log/forge-install.log) 2>&1
echo "forge install started $(date -Is)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q git curl ca-certificates
rm -rf /opt/forge/src
git clone --depth 1 --branch "__BRANCH__" "__REPO__" /opt/forge/src
ANTHROPIC_API_KEY="__ANTHROPIC_API_KEY__" APP_TOKEN="__APP_TOKEN__" FORGE_DOMAIN="__DOMAIN__" \
  bash /opt/forge/src/server/deploy/install.sh
echo "forge install finished $(date -Is)"

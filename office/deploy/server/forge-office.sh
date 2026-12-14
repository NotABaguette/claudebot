#!/usr/bin/env bash
# Forge Office server tool (Ubuntu 24.04 x86-64, no internet needed).
#
#   forge-office.sh install [--accept-test-bundle] [<bundle-dir>]   (default: the bundle this script is in)
#        everything in one go: Docker from the bundled .debs if missing, folders, secrets, images, start,
#        Nextcloud + ONLYOFFICE, live co-editing (relay, JWT secret into ONLYOFFICE, Nextcloud and Forge's vault),
#        the Office tools (a Nextcloud service user, its app password and the "AI Workspace" folder, connected to
#        every team), memory and the file index; then health and one summary. No manual step afterwards. Pins
#        the release public key (RELEASE_PUBKEY below) when it is set. Safe to run again.
#   forge-office update [--accept-test-bundle] <bundle-dir>
#        only from the INSTALLED tool (/usr/local/sbin/forge-office), never from the incoming bundle's copy:
#        verify sums and the release signature, back up, load, start, health; rolls back on failure. A bundle
#        without a valid release signature is refused unless --accept-test-bundle is given.
#   forge-office.sh backup                  database dump + cold copy of every data folder
#   forge-office.sh rollback [backup-dir]   restore a backup (default: the newest) and the release it came from
#   forge-office.sh status                  version, containers, health, disk
#   forge-office.sh uninstall [--purge] [--yes]
#        stop and remove the stack, the team machines, the forge-office images and the forge-office command;
#        --purge also deletes all data, settings and backups. Asks first unless --yes. Docker itself stays.
#
# Run as root (sudo). install reads its answers as KEY=VALUE lines from standard input after a line
# FORGE-OFFICE-INPUT and up to a line END (what Install-ForgeOffice.ps1 sends; anything before the marker, such as
# a sudo password line, is ignored). Keys: HOST, MODEL_BASE_URL, MODEL_API_KEY, MODEL_PROVIDER (openai or
# anthropic). On a terminal without that input it asks. A blank model URL/key is fine: set them later in Forge's
# Settings screen.
#
# Secrets are written only to /etc/forge-office/office.env and /srv/forge/config/forge.env (root, mode 600), and
# for one start to /srv/forge/config/office-seed.env (600), which Forge moves into its vault and deletes. Nothing
# here prints a password or token: the summary names the file that holds it.

set -Eeuo pipefail
umask 077

PROJECT=forge-office
OPT=/opt/forge-office
RELEASES=$OPT/releases
CURRENT=$OPT/current
ETC=/etc/forge-office
OFFICE_ENV=$ETC/office.env
FORGE_DATA=/srv/forge
FORGE_ENV=$FORGE_DATA/config/forge.env
DATA=/srv/forge-office
BACKUPS=$DATA/backups
SHARED=$DATA/shared
KEEP_BACKUPS=${FO_KEEP_BACKUPS:-3}
# The release signing public key ("ssh-ed25519 AAAA... comment"), the same line as $ReleasePublicKey in
# windows/ForgeOffice.Common.ps1. Empty until the owner creates the key (README.md, "Release signatures").
RELEASE_PUBKEY=''
SIGNERS=$ETC/allowed_signers
# ONLYOFFICE's own network: it may reach only Nextcloud's fixed address there (local-production-linux.json).
DS_NET_GATEWAY=172.31.252.1
DS_NEXTCLOUD_IP=172.31.252.2
# The co-editing relay's fixed address there (compose.yaml coedit-relay): ONLYOFFICE's only way to Forge.
DS_RELAY_IP=172.31.252.4
# The one-shot hand-over to Forge (server/src/seed.ts) and the Office tools' Nextcloud account.
SEED_FILE=/srv/forge/config/office-seed.env
SEED_TIMEOUT=${FO_SEED_TIMEOUT:-180}
DESK_USER=forgedesk
DESK_ROOT="/AI Workspace"
SBIN_LINK=/usr/local/sbin/forge-office
HEALTH_TIMEOUT=${FO_HEALTH_TIMEOUT:-900}
HEALTH_INTERVAL=${FO_HEALTH_INTERVAL:-10}
# The public HTTPS check (through Caddy, with its certificate) only informs: FO_TLS_CHECK=0 skips it.
TLS_TRIES=${FO_TLS_TRIES:-5}
TLS_DELAY=${FO_TLS_DELAY:-5}
# Loopback addresses the services publish (compose.yaml): the health check never depends on a certificate.
NEXTCLOUD_LOCAL=${FO_NEXTCLOUD_LOCAL:-http://127.0.0.1:8080}
ONLYOFFICE_LOCAL=${FO_ONLYOFFICE_LOCAL:-http://127.0.0.1:8088}
FORGE_LOCAL=${FO_FORGE_LOCAL:-http://127.0.0.1:8787}
DESK_LOCAL=${FO_DESK_LOCAL:-http://127.0.0.1:8790}
SERVICES=(caddy forge-server nextcloud-db redis nextcloud onlyoffice desk-api coedit-relay)
# Folders a backup copies (cold, with the stack stopped) and a rollback restores.
DATA_PATHS=(srv/forge srv/forge-office/nextcloud srv/forge-office/nextcloud-db srv/forge-office/onlyoffice
  srv/forge-office/onlyoffice-plugins srv/forge-office/shared srv/forge-office/caddy srv/forge-office/desk
  etc/forge-office)

log() { printf '==> %s\n' "$*" >&2; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

need_root() { [ "$(id -u)" -eq 0 ] || die "run as root: sudo $0 <command>"; }

current_version() { if [ -f "$CURRENT/VERSION" ]; then tr -d '[:space:]' <"$CURRENT/VERSION"; fi; }

compose() { # compose <release-dir> args...
  local dir=$1; shift
  docker compose --project-name "$PROJECT" --env-file "$OFFICE_ENV" -f "$dir/compose.yaml" "$@"
}

occ() { compose "$CURRENT" exec -T -u www-data nextcloud php occ "$@"; }
# occ_env <VAR> args...: occ with one variable passed through from this environment by name (docker exec -e VAR),
# so a password reaches occ's --password-from-env without ever being on a command line.
occ_env() { local var=$1; shift; compose "$CURRENT" exec -T -e "$var" -u www-data nextcloud php occ "$@"; }

env_value() { # env_value <file> <KEY>
  sed -n "s/^$2=//p" "$1" | tail -n 1
}

random_secret() { head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "${1:-32}"; }

set_env() { # set_env <file> <KEY> <value>: replace or add one line; the file stays root only (600)
  local tmp
  tmp=$(mktemp "$1.XXXXXX")
  { grep -v "^$2=" "$1" 2>/dev/null || true; printf '%s=%s\n' "$2" "$3"; } >"$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$1"
}

ensure_secret() { # ensure_secret <file> <KEY> <length>: generated once, never rotated by a re-run or an update
  grep -q "^$2=" "$1" 2>/dev/null && return 0
  printf '%s=%s\n' "$2" "$(random_secret "$3")" >>"$1"
  chmod 600 "$1"
}

# ---------------------------------------------------------------------------------------------------------------
# bundle checks

verify_bundle() { # verify_bundle <bundle-dir> <accept-test 0|1>
  local b=$1 accept_test=${2:-0}
  if ! { [ -f "$b/SHA256SUMS" ] && [ -f "$b/VERSION" ] && [ -f "$b/compose.yaml" ]; }; then die "$b is not a Forge Office bundle"; fi
  log "Checking SHA-256 of every file in $b"
  (cd "$b" && sha256sum --check --strict --quiet SHA256SUMS) || die "checksum mismatch: the bundle is damaged or was changed"
  # every file is listed (nothing slipped in), apart from the checksum list and its signature
  local unlisted
  unlisted=$(cd "$b" && find . -type f ! -name SHA256SUMS ! -name SHA256SUMS.sig ! -name SIGNING -printf '%P\n' |
    sort | comm -23 - <(sed -E 's/^[0-9a-f]{64}  //' SHA256SUMS | sort))
  [ -z "$unlisted" ] || die "files not in SHA256SUMS: $unlisted"
  # Fail closed: a valid release signature, or an explicit --accept-test-bundle.
  if [ -f "$SIGNERS" ] && [ -f "$b/SHA256SUMS.sig" ] &&
    ssh-keygen -Y verify -f "$SIGNERS" -I forge-office-release -n forge-office-bundle \
      -s "$b/SHA256SUMS.sig" <"$b/SHA256SUMS" >/dev/null 2>&1; then
    log "Release signature verified"
  elif [ "$accept_test" = 1 ]; then
    warn "NO VALID RELEASE SIGNATURE (signing: $(cat "$b/SIGNING" 2>/dev/null || echo none); key pinned: $([ -f "$SIGNERS" ] && echo yes || echo no)). Accepting it because --accept-test-bundle was given."
  else
    die "the bundle has no valid release signature (signing: $(cat "$b/SIGNING" 2>/dev/null || echo none); key pinned in $SIGNERS: $([ -f "$SIGNERS" ] && echo yes || echo no)). Refused. For a test build only, add --accept-test-bundle."
  fi
  log "Bundle $(tr -d '[:space:]' <"$b/VERSION") verified"
}

check_space() { # check_space <path> <bytes-needed>
  local avail
  avail=$(df -PB1 "$1" | awk 'NR==2 {print $4}')
  [ "$avail" -ge "$2" ] || die "not enough free space on $1: need $(( $2 / 1048576 )) MB, have $(( avail / 1048576 )) MB"
}

# ---------------------------------------------------------------------------------------------------------------
# install pieces

install_docker() { # install_docker <bundle-dir>
  if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
    log "Docker present: $(docker --version)"
  else
    local debs=("$1"/debs/*.deb)
    [ -e "${debs[0]}" ] || die "Docker is not installed and the bundle has no debs/ folder"
    log "Installing Docker Engine from the bundle (${#debs[@]} packages)"
    dpkg -i "${debs[@]}" || die "dpkg could not install Docker (missing system packages? see the output above)"
  fi
  systemctl enable --now docker >/dev/null 2>&1 || true
  docker info >/dev/null || die "the Docker daemon is not running"
}

make_folders() {
  install -d -m 755 -o root -g root /srv/forge "$DATA" "$OPT" "$RELEASES"
  install -d -m 700 -o root -g root /srv/forge/config "$ETC" "$BACKUPS"
  install -d -m 750 -o 33 -g 33 "$DATA/nextcloud"
  install -d -m 700 -o 999 -g 999 "$DATA/nextcloud-db"
  install -d -m 700 -o 10020 -g 10020 "$DATA/caddy"
  install -d -m 755 -o root -g root "$DATA/onlyoffice" "$DATA/onlyoffice-plugins"
  # the Desk's ledger and file index; Forge's co-editing socket (the relay, uid 10020, connects to it);
  # the folder where Forge writes the Desk's token hash (mounted read-only into desk-api)
  install -d -m 700 -o 10002 -g 10002 "$DATA/desk"
  install -d -m 750 -o root -g 10020 "$DATA/coedit-run"
  install -d -m 711 -o root -g root /srv/forge/office
  install -d -m 755 -o root -g root /srv/forge/office/desk-access
  local d
  for d in data lib db logs; do install -d -m 755 "$DATA/onlyoffice/$d"; done
  # Shared folder: Nextcloud writes as www-data (33), Forge and its team machines as root. A default ACL gives
  # www-data read/write on whatever either side creates.
  install -d -m 2775 -o 33 -g 33 "$SHARED"
  if command -v setfacl >/dev/null; then
    setfacl -R -m u:33:rwX,g:33:rwX "$SHARED"
    setfacl -R -d -m u:33:rwX,g:33:rwX "$SHARED"
  else
    warn "setfacl not found (package acl): files Forge writes into $SHARED may be read-only in Nextcloud"
  fi
}

read_answers() { # sets HOST MODEL_BASE_URL MODEL_API_KEY MODEL_PROVIDER
  HOST=${FO_HOST:-} MODEL_BASE_URL=${FO_MODEL_BASE_URL:-} MODEL_API_KEY=${FO_MODEL_API_KEY:-} MODEL_PROVIDER=${FO_MODEL_PROVIDER:-}
  local line seen=0
  if [ ! -t 0 ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      line=${line%$'\r'}
      if [ "$seen" = 0 ]; then [ "$line" = FORGE-OFFICE-INPUT ] && seen=1; continue; fi
      [ "$line" = END ] && break
      case $line in
        HOST=*) HOST=${line#HOST=} ;;
        MODEL_BASE_URL=*) MODEL_BASE_URL=${line#MODEL_BASE_URL=} ;;
        MODEL_API_KEY=*) MODEL_API_KEY=${line#MODEL_API_KEY=} ;;
        MODEL_PROVIDER=*) MODEL_PROVIDER=${line#MODEL_PROVIDER=} ;;
      esac
    done
  elif [ -z "$HOST" ]; then
    local guess
    guess=$(hostname -I 2>/dev/null | awk '{print $1}')
    read -r -p "LAN address or host name of this server (what people type in the browser) [$guess]: " HOST
    HOST=${HOST:-$guess}
    read -r -p "LLM gateway base URL (blank: set later in Forge's Settings): " MODEL_BASE_URL
    read -r -s -p "LLM gateway API key (hidden; blank: later): " MODEL_API_KEY; echo >&2
    read -r -p "Gateway API style, openai or anthropic [openai]: " MODEL_PROVIDER
  fi
  MODEL_PROVIDER=${MODEL_PROVIDER:-openai}
  [ -n "$HOST" ] || HOST=$(hostname -I | awk '{print $1}')
  [[ $HOST =~ ^[A-Za-z0-9.-]+$ ]] || die "bad host name or address: $HOST"
  [[ $MODEL_PROVIDER =~ ^(openai|anthropic)$ ]] || die "MODEL_PROVIDER must be openai or anthropic"
  [[ -z $MODEL_BASE_URL || $MODEL_BASE_URL =~ ^https?://[^[:space:]]+$ ]] || die "bad model base URL: $MODEL_BASE_URL"
  [[ $MODEL_API_KEY != *[[:space:]]* ]] || die "the API key contains spaces"
}

write_env_files() {
  if [ -f "$OFFICE_ENV" ]; then
    log "$OFFICE_ENV exists: keeping its secrets"
  else
    log "Writing $OFFICE_ENV (generated secrets)"
    cat >"$OFFICE_ENV" <<EOF
# Forge Office settings and generated secrets. Root only (600). Do not copy into the repository.
FORGE_OFFICE_HOST=$HOST
NEXTCLOUD_ADMIN_USER=admin
NEXTCLOUD_ADMIN_PASSWORD=$(random_secret 24)
NEXTCLOUD_DB_PASSWORD=$(random_secret 32)
REDIS_PASSWORD=$(random_secret 32)
ONLYOFFICE_JWT_SECRET=$(random_secret 40)
EOF
    chmod 600 "$OFFICE_ENV"
  fi
  if [ -f "$FORGE_ENV" ] && grep -q '^APP_TOKEN=' "$FORGE_ENV"; then
    log "$FORGE_ENV exists: keeping the app token and model settings"
  else
    log "Writing $FORGE_ENV"
    {
      echo "# Forge settings (also edited by Forge's Settings screen). Root only (600)."
      echo "APP_TOKEN=$(random_secret 40)"
      echo "FORGE_PUBLIC_URL=https://$HOST:8443"
      echo "MODEL_PROVIDER=$MODEL_PROVIDER"
      [ -z "$MODEL_BASE_URL" ] || echo "MODEL_BASE_URL=$MODEL_BASE_URL"
      [ -z "$MODEL_API_KEY" ] || echo "MODEL_API_KEY=$MODEL_API_KEY"
    } >"$FORGE_ENV"
    chmod 600 "$FORGE_ENV"
  fi
  ensure_env_keys
}

# Keys later releases added, for installs made before them (generated once, kept afterwards).
ensure_env_keys() {
  ensure_secret "$OFFICE_ENV" ONLYOFFICE_JWT_SECRET 40
  ensure_secret "$OFFICE_ENV" FORGE_DESK_NC_PASSWORD 32
}

load_images() { # load_images <bundle-dir>
  local f
  for f in "$1"/images/*.tar.gz; do
    log "docker load $(basename "$f")"
    docker load -q -i "$f" >/dev/null || die "docker load failed for $f"
  done
}

stage_release() { # stage_release <bundle-dir>; prints the release dir
  local b=$1 v dir
  v=$(tr -d '[:space:]' <"$b/VERSION")
  dir=$RELEASES/$v
  rm -rf "$dir.new"
  install -d -m 755 "$dir.new/caddy" "$dir.new/apps"
  cp "$b/compose.yaml" "$b/VERSION" "$b/SHA256SUMS" "$b/forge-office.sh" "$dir.new/"
  [ -f "$b/manifest.json" ] && cp "$b/manifest.json" "$dir.new/"
  cp "$b/caddy/Caddyfile" "$dir.new/caddy/"
  if [ -f "$b/caddy/Caddyfile.coedit" ]; then cp "$b/caddy/Caddyfile.coedit" "$dir.new/caddy/"; fi
  cp "$b"/apps/*.tar.gz "$dir.new/apps/" 2>/dev/null || true
  if [ -d "$b/onlyoffice-plugins" ]; then cp -r "$b/onlyoffice-plugins" "$dir.new/"; fi
  chmod -R go+rX "$dir.new"
  chmod 755 "$dir.new/forge-office.sh"
  rm -rf "$dir"
  mv "$dir.new" "$dir"
  echo "$dir"
}

switch_current() { # switch_current <release-dir>
  ln -sfn "$1" "$CURRENT.tmp" && mv -Tf "$CURRENT.tmp" "$CURRENT"
  ln -sfn "$CURRENT/forge-office.sh" "$SBIN_LINK"
}

# Built-in ONLYOFFICE plugins come from the image; the folder is a bind mount over sdkjs-plugins, so it is
# refreshed from each release's image, and the bundle's own plugins (Forge AI) are copied in beside them.
seed_onlyoffice_plugins() { # seed_onlyoffice_plugins <release-dir>
  local rel=$1 img tmp
  # the image this release's compose.yaml runs (its tag is the build version, not necessarily VERSION)
  img=$(sed -n 's/^[[:space:]]*image:[[:space:]]*\(forge-office-onlyoffice:[^[:space:]]*\).*/\1/p' "$rel/compose.yaml" | head -n 1)
  [ -n "$img" ] || die "no ONLYOFFICE image in $rel/compose.yaml"
  tmp=$(mktemp -d)
  docker run --rm --entrypoint tar "$img" -C /var/www/onlyoffice/documentserver/sdkjs-plugins -cf - . |
    tar -C "$tmp" -xf - || die "could not copy the built-in ONLYOFFICE plugins out of the image"
  cp -a "$tmp"/. "$DATA/onlyoffice-plugins/"
  rm -rf "$tmp"
  local p guid
  for p in "$rel"/onlyoffice-plugins/*/; do
    [ -f "$p/config.json" ] || continue
    guid=$(sed -n 's/.*"guid"[[:space:]]*:[[:space:]]*"\(asc\.\)\{0,1\}\({[^"]*}\)".*/\2/p' "$p/config.json" | head -n 1)
    [ -n "$guid" ] || { warn "no guid in $p/config.json, plugin skipped"; continue; }
    rm -rf "${DATA:?}/onlyoffice-plugins/$guid"
    cp -r "$p" "$DATA/onlyoffice-plugins/$guid"
    log "ONLYOFFICE plugin $(basename "$p") installed as $guid"
  done
  chmod -R a+rX "$DATA/onlyoffice-plugins"
}

# ONLYOFFICE settings on top of the image's (node-config loads local-production-linux.json last; compose mounts
# it read-only, so it survives container re-creation):
#  - outgoing requests (document download, save callbacks): private and metadata addresses refused, except
#    Nextcloud's and the co-editing relay's fixed addresses on ONLYOFFICE's own network (never the gateway:
#    that would open every host port bound to 0.0.0.0 to documents);
#  - incoming API calls only from that network's gateway (Caddy through Docker's proxy), Nextcloud and loopback;
#  - plugins shipped in the bundle (Forge AI) start with every editor.
write_onlyoffice_config() { # write_onlyoffice_config <release-dir>
  local guids="" p g
  for p in "$1"/onlyoffice-plugins/*/config.json; do
    [ -f "$p" ] || continue
    g=$(sed -n 's/.*"guid"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$p" | head -n 1)
    [ -n "$g" ] && guids="$guids${guids:+,}\"$g\""
  done
  cat >"$DATA/onlyoffice/local-production-linux.json" <<EOF
{
  "services": {
    "CoAuthoring": {
      "request-filtering-agent": {
        "allowPrivateIPAddress": false,
        "allowMetaIPAddress": false,
        "allowIPAddressList": ["$DS_NEXTCLOUD_IP", "$DS_RELAY_IP"],
        "denyIPAddressList": []
      },
      "ipfilter": {
        "rules": [
          { "address": "127.0.0.1", "allowed": true },
          { "address": "$DS_NET_GATEWAY", "allowed": true },
          { "address": "$DS_NEXTCLOUD_IP", "allowed": true },
          { "address": "*", "allowed": false }
        ],
        "useforwardedheader": false,
        "errorcode": 403
      },
      "plugins": { "uri": "/sdkjs-plugins", "autostart": [$guids] }
    }
  }
}
EOF
  chmod 644 "$DATA/onlyoffice/local-production-linux.json"
}

# The release public key compiled into this (installed or installing) script, pinned for later updates.
pin_release_key() {
  [ -n "$RELEASE_PUBKEY" ] || return 0
  [ -f "$SIGNERS" ] && return 0
  printf 'forge-office-release namespaces="forge-office-bundle" %s\n' "$RELEASE_PUBKEY" >"$SIGNERS"
  chmod 644 "$SIGNERS"
  log "Pinned the release public key in $SIGNERS"
}

parse_bundle_args() { # sets ACCEPT_TEST and BUNDLE_DIR
  ACCEPT_TEST=0 BUNDLE_DIR=""
  while [ $# -gt 0 ]; do
    case $1 in
      --accept-test-bundle) ACCEPT_TEST=1 ;;
      -*) die "unknown option $1" ;;
      *) [ -z "$BUNDLE_DIR" ] || die "one bundle folder only"; BUNDLE_DIR=$1 ;;
    esac
    shift
  done
  # install from inside an unpacked bundle: the bundle is the folder this script sits in
  if [ -z "$BUNDLE_DIR" ] && [ -n "${DEFAULT_BUNDLE:-}" ] && [ -f "$DEFAULT_BUNDLE/SHA256SUMS" ]; then
    BUNDLE_DIR=$DEFAULT_BUNDLE
  fi
  [ -n "$BUNDLE_DIR" ] || die "missing <bundle-dir>"
  BUNDLE_DIR=$(realpath "$BUNDLE_DIR")
}

# Installs (or upgrades) a Nextcloud app from the release's apps/<id>.tar.gz and enables it. 1 if not bundled.
install_app() { # install_app <app-id>
  # App-store tarballs differ in their top folder (./id/, id/, or id-version/): unpack to a temp dir and find appinfo.
  local id=$1 tgz tmp src want have
  tgz="$CURRENT/apps/$id.tar.gz"
  [ -f "$tgz" ] || return 1
  tmp=$(mktemp -d)
  tar -xzf "$tgz" -C "$tmp"
  src=$(find "$tmp" -maxdepth 3 -path '*/appinfo/info.xml' -print | head -n 1)
  if [ -z "$src" ]; then rm -rf "$tmp"; log "WARNING: $tgz holds no appinfo/info.xml"; return 1; fi
  src=$(dirname "$(dirname "$src")")
  want=$(sed -n 's:.*<version>\(.*\)</version>.*:\1:p' "$src/appinfo/info.xml" | head -n 1)
  have=$(sed -n 's:.*<version>\(.*\)</version>.*:\1:p' "$DATA/nextcloud/custom_apps/$id/appinfo/info.xml" 2>/dev/null | head -n 1 || true)
  if [ "$want" != "$have" ]; then
    log "Installing the Nextcloud app $id $want"
    rm -rf "${DATA:?}/nextcloud/custom_apps/$id"
    mkdir -p "$DATA/nextcloud/custom_apps"
    cp -a "$src" "$DATA/nextcloud/custom_apps/$id"
    chown -R 33:33 "$DATA/nextcloud/custom_apps/$id"
    [ -z "$have" ] || occ upgrade
  fi
  rm -rf "$tmp"
  if ! occ app:enable "$id"; then
    log "WARNING: occ app:enable $id failed (unpacked from $(tar -tzf "$tgz" | head -n 3 | tr '\n' ' '))"
    occ app:list | sed -n "/$id/p" >&2 || true
    return 1
  fi
}

# Nextcloud side, idempotent: offline mode, ONLYOFFICE connector, "AI Tasks" link, "AI Workspace" storage.
configure_nextcloud() {
  local host jwt
  host=$(env_value "$OFFICE_ENV" FORGE_OFFICE_HOST)
  jwt=$(env_value "$OFFICE_ENV" ONLYOFFICE_JWT_SECRET)
  log "Configuring Nextcloud (offline, ONLYOFFICE, AI Workspace)"
  occ config:system:set appstoreenabled --type=boolean --value=false >/dev/null
  occ config:system:set has_internet_connection --type=boolean --value=false >/dev/null
  occ config:system:set overwritehost --value="$host" >/dev/null
  occ config:system:set trusted_domains 0 --value=localhost >/dev/null
  occ config:system:set trusted_domains 1 --value="$host" >/dev/null
  occ config:system:set trusted_domains 2 --value=nextcloud >/dev/null
  # Forge (host network) checks live-sheet callers' Nextcloud sessions at http://127.0.0.1:8080
  occ config:system:set trusted_domains 3 --value=127.0.0.1 >/dev/null
  occ config:system:set maintenance_window_start --type=integer --value=1 >/dev/null

  # ONLYOFFICE connector from the bundle (the app store is unreachable)
  if install_app onlyoffice; then
    occ config:app:set onlyoffice DocumentServerUrl --value="https://$host/ds/" >/dev/null
    occ config:app:set onlyoffice DocumentServerInternalUrl --value="http://onlyoffice/" >/dev/null
    occ config:app:set onlyoffice StorageUrl --value="http://nextcloud/" >/dev/null
    occ config:app:set onlyoffice jwt_secret --value="$jwt" >/dev/null
    occ config:app:set onlyoffice jwt_header --value=Authorization >/dev/null
    occ onlyoffice:documentserver --check || warn "ONLYOFFICE check failed (see above); documents may not open"
  else
    warn "no ONLYOFFICE connector in this release (apps/onlyoffice.tar.gz)"
  fi

  # "AI Tasks" in Nextcloud's top bar: Forge's Tasks page (External sites app; opens Forge directly)
  if install_app external; then
    local sites
    sites=$(printf '{"1":{"id":1,"name":"AI Tasks","url":"https://%s:8443/app/tasks","lang":"","type":"link","device":"","icon":"external.svg","groups":[],"redirect":true}}' "$host")
    occ config:app:set external sites --value="$sites" >/dev/null
    occ config:app:set external max_site --value=1 >/dev/null
  else
    warn "no External sites app in this release (apps/external.tar.gz): no AI Tasks entry"
  fi

  # "AI Workspace": the shared folder, visible to every user, changes picked up on every access
  occ app:enable files_external >/dev/null
  local id
  id=$(occ files_external:list --output=json | tr '{' '\n' | grep -E '"mount_point":"(\\/|/)AI Workspace"' |
    sed -n 's/.*"mount_id":\([0-9]*\).*/\1/p' | head -n 1 || true)
  if [ -z "$id" ]; then
    id=$(occ files_external:create "AI Workspace" local null::null -c datadir="$SHARED" --output=json | tr -dc '0-9')
    log "Created the AI Workspace external storage (mount $id)"
  fi
  occ files_external:option "$id" filesystem_check_changes 1 >/dev/null
  occ files_external:option "$id" enable_sharing true >/dev/null
}

# ---------------------------------------------------------------------------------------------------------------
# Office tools, co-editing and memory: wired into Forge with no manual step

nc_auth_ok() { # nc_auth_ok <user> <password> [path]: WebDAV on loopback answers 207 (the password goes to curl on stdin)
  local code
  code=$(printf 'user = "%s:%s"\n' "$1" "$2" | curl -s -o /dev/null -w '%{http_code}' --max-time 15 -K - \
    -X PROPFIND -H 'Depth: 0' "$NEXTCLOUD_LOCAL/remote.php/dav/files/$1/${3:-}" 2>/dev/null || true)
  [ "$code" = 207 ]
}

# The Office tools' Nextcloud account: a service user and an app password (in office.env). Idempotent: a valid
# app password is kept; a missing or revoked one is replaced.
ensure_desk_account() {
  local pw app out=""
  pw=$(env_value "$OFFICE_ENV" FORGE_DESK_NC_PASSWORD)
  if ! occ user:info "$DESK_USER" >/dev/null 2>&1; then
    log "Creating the Nextcloud service user $DESK_USER (the account the AI's Office tools use)"
    OC_PASS=$pw occ_env OC_PASS user:add --password-from-env --display-name "Forge Office AI" "$DESK_USER" >/dev/null ||
      { warn "could not create the Nextcloud user $DESK_USER"; return 1; }
  fi
  app=$(env_value "$OFFICE_ENV" FORGE_DESK_APP_PASSWORD)
  if [ -n "$app" ] && nc_auth_ok "$DESK_USER" "$app"; then
    log "The $DESK_USER app password is valid: kept"
    return 0
  fi
  log "Creating an app password for $DESK_USER (stored in $OFFICE_ENV, not shown)"
  out=$(NC_PASS=$pw occ_env NC_PASS user:auth-tokens:add --password-from-env "$DESK_USER" 2>/dev/null) ||
    out=$(NC_PASS=$pw occ_env NC_PASS user:add-app-password --password-from-env "$DESK_USER" 2>/dev/null) ||
    { warn "occ could not create an app password for $DESK_USER"; return 1; }
  app=$(printf '%s\n' "$out" | tr -d '\r' | grep -E '^[A-Za-z0-9-]{20,}$' | tail -n 1 || true)
  [ -n "$app" ] || { warn "occ printed no app password for $DESK_USER"; return 1; }
  set_env "$OFFICE_ENV" FORGE_DESK_APP_PASSWORD "$app"
}

# The one-shot hand-over to Forge (server/src/seed.ts): the co-editing JWT secret and the Office account. Forge
# seals them in its vault at its next start, adds the "office" connection for every team, and deletes the file.
# The same values every time (from office.env), so a re-run or an update never rotates anything.
seed_forge() {
  local jwt app tmp
  jwt=$(env_value "$OFFICE_ENV" ONLYOFFICE_JWT_SECRET)
  app=$(env_value "$OFFICE_ENV" FORGE_DESK_APP_PASSWORD)
  [ "${#jwt}" -ge 32 ] || { warn "ONLYOFFICE_JWT_SECRET in $OFFICE_ENV is shorter than 32 characters"; return 1; }
  install -d -m 700 "$(dirname "$SEED_FILE")"
  tmp=$(mktemp "$SEED_FILE.XXXXXX")
  {
    echo "# One-shot hand-over to Forge (seed.ts): read at its next start, sealed in its vault, then deleted."
    printf 'ONLYOFFICE_JWT_SECRET=%s\n' "$jwt"
    if [ -n "$app" ]; then
      printf 'NEXTCLOUD_URL=%s\nNEXTCLOUD_USER=%s\nNEXTCLOUD_APP_PASSWORD=%s\nNEXTCLOUD_ROOT=%s\n' \
        "$NEXTCLOUD_LOCAL" "$DESK_USER" "$app" "$DESK_ROOT"
    fi
  } >"$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$SEED_FILE"
}

wait_seed_imported() { # 0 once Forge has taken the seed (the file is gone)
  local deadline=$(( $(date +%s) + SEED_TIMEOUT ))
  while [ -e "$SEED_FILE" ]; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
      warn "Forge has not taken $SEED_FILE yet (docker logs $PROJECT-forge-server-1, 'installer seed')"
      return 1
    fi
    sleep 2
  done
  log "Forge took the co-editing secret and the Office account into its vault"
}

wire_office() {
  ensure_desk_account || return 1
  seed_forge || return 1
  log "Restarting forge-server so it takes over the seed"
  compose "$CURRENT" restart forge-server >&2 || return 1
  wait_seed_imported || return 1
}

# ---------------------------------------------------------------------------------------------------------------
# health

container_health() { # container_health <service>
  local id
  id=$(compose "$CURRENT" ps -q "$1" 2>/dev/null || true)
  [ -n "$id" ] || { echo missing; return; }
  docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id"
}

local_ok() { # local_ok <url> <pattern>: plain HTTP on loopback, no TLS, no name resolution
  curl -fsS --max-time 10 "$1" 2>/dev/null | grep -q "$2"
}

https_ok() { # https_ok <port> <path> <pattern>: through Caddy with its certificate (informative only)
  local host
  host=$(env_value "$OFFICE_ENV" FORGE_OFFICE_HOST)
  curl -sS --max-time 15 --cacert "$DATA/caddy/caddy/pki/authorities/local/root.crt" --resolve "$host:$1:127.0.0.1" "https://$host:$1$2" 2>/dev/null | grep -q "$3"
}

# The public side: Caddy's certificate and routing. It never fails an install or an update (and so never starts
# a rollback): a certificate that isn't issued yet is not a broken release. Retries with backoff, then a note.
check_tls() {
  local i delay=$TLS_DELAY
  if [ "$TLS_TRIES" -le 0 ] || [ "${FO_TLS_CHECK:-1}" = 0 ]; then log "Public HTTPS check skipped"; return 0; fi
  for ((i = 1; i <= TLS_TRIES; i++)); do
    if https_ok 443 /status.php '"installed":true' && https_ok 8443 /app/ '<'; then
      log "Public HTTPS: Nextcloud and Forge answer through Caddy"
      return 0
    fi
    if [ "$i" -lt "$TLS_TRIES" ]; then
      log "Public HTTPS not answering yet (try $i/$TLS_TRIES; the certificate may still be on its way); next try in ${delay}s"
      sleep "$delay"
      delay=$((delay * 2 > 120 ? 120 : delay * 2))
    fi
  done
  warn "public HTTPS did not answer after $TLS_TRIES tries. The services are healthy on this machine; check Caddy (docker logs $PROJECT-caddy-1) and the address. This does not fail the install."
  return 0
}

# Healthy means: every container reports healthy, and Nextcloud and ONLYOFFICE answer on their loopback ports.
wait_healthy() {
  local deadline s h bad
  deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
  log "Waiting for the services to report healthy (up to ${HEALTH_TIMEOUT}s)"
  while :; do
    bad=""
    for s in "${SERVICES[@]}"; do
      h=$(container_health "$s")
      [ "$h" = healthy ] || bad="$bad $s=$h"
    done
    if [ -z "$bad" ]; then
      local_ok "$NEXTCLOUD_LOCAL/status.php" '"installed":true' || bad="$bad nextcloud-http"
      local_ok "$ONLYOFFICE_LOCAL/healthcheck" true || bad="$bad onlyoffice-http"
      if [ -z "$bad" ]; then
        log "Healthy: every service, and Nextcloud and ONLYOFFICE answer on loopback"
        return 0
      fi
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      warn "not healthy:$bad"
      compose "$CURRENT" ps >&2 || true
      return 1
    fi
    sleep "$HEALTH_INTERVAL"
  done
}

# ---------------------------------------------------------------------------------------------------------------
# backup and restore

maintenance() { # maintenance on|off (best effort)
  occ maintenance:mode "--$1" >/dev/null 2>&1 || true
}

do_backup() { # prints the backup dir
  [ -L "$CURRENT" ] || die "nothing installed yet"
  local v ts dir
  v=$(current_version)
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  dir=$BACKUPS/$ts-$v
  local need
  need=$({ du -sb --exclude="$BACKUPS" "${DATA_PATHS[@]/#//}" 2>/dev/null || true; } | awk '{s+=$1} END {print s+0}')
  check_space "$BACKUPS" $(( need + need / 10 + 104857600 ))
  install -d -m 700 "$dir"
  log "Backup $dir"
  # SQL dump under maintenance mode, then a cold copy of everything with the stack stopped (that copy is what a
  # rollback restores; the dump is the portable extra). Maintenance is off again before the copy, so restored
  # data starts normally.
  maintenance on
  if [ "$(container_health nextcloud-db)" = healthy ]; then
    compose "$CURRENT" exec -T nextcloud-db pg_dump -U nextcloud -Fc nextcloud >"$dir/nextcloud.pgdump" ||
      die "pg_dump of the Nextcloud database failed"
  else
    warn "Nextcloud database not running: no SQL dump, the cold copy below still has it"
  fi
  maintenance off
  compose "$CURRENT" stop >&2
  tar -C / --exclude=srv/forge-office/backups -cf "$dir/data.tar" "${DATA_PATHS[@]}" ||
    die "copying the data folders failed (the stack is stopped; start it with: forge-office.sh status / compose up)"
  echo "$v" >"$dir/VERSION"
  (cd "$dir" && sha256sum ./* >SHA256SUMS)
  # keep the newest $KEEP_BACKUPS
  find "$BACKUPS" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort | head -n "-$KEEP_BACKUPS" |
    while read -r old; do rm -rf "${BACKUPS:?}/$old"; done
  echo "$dir"
}

restore_backup() { # restore_backup <backup-dir>
  local dir=$1 v
  if ! { [ -f "$dir/data.tar" ] && [ -f "$dir/VERSION" ]; }; then die "$dir is not a backup"; fi
  (cd "$dir" && sha256sum --check --quiet SHA256SUMS) || die "backup $dir is damaged"
  v=$(tr -d '[:space:]' <"$dir/VERSION")
  [ -d "$RELEASES/$v" ] || die "release $v is not on this server any more ($RELEASES)"
  log "Restoring $dir (release $v)"
  if [ -L "$CURRENT" ]; then compose "$CURRENT" down --remove-orphans >&2 || true; fi
  local p
  for p in "${DATA_PATHS[@]}"; do
    rm -rf "/${p:?}.restore-old"
    if [ -e "/$p" ]; then mv "/$p" "/$p.restore-old"; fi
  done
  if ! tar -C / -xpf "$dir/data.tar"; then
    for p in "${DATA_PATHS[@]}"; do
      if [ -e "/$p.restore-old" ]; then rm -rf "/${p:?}"; mv "/$p.restore-old" "/$p"; fi
    done
    die "restore failed; the previous data is back in place"
  fi
  for p in "${DATA_PATHS[@]}"; do rm -rf "/${p:?}.restore-old"; done
  switch_current "$RELEASES/$v"
  compose "$CURRENT" up -d --remove-orphans >&2
  wait_healthy || { warn "release $v is not healthy after the restore"; return 1; }
  log "Back on release $v"
}

prune_images() { # keep the images of the current release and of releases that backups point to
  local keep r
  keep=" $(current_version) "
  for r in "$BACKUPS"/*/VERSION; do [ -f "$r" ] && keep+="$(tr -d '[:space:]' <"$r") "; done
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep '^forge-office-' | while read -r img; do
    case $keep in *" ${img##*:} "*) ;; *) docker image rm "$img" >/dev/null 2>&1 || true ;; esac
  done
  for r in "$RELEASES"/*/; do
    r=$(basename "$r"); case $keep in *" $r "*) ;; *) rm -rf "${RELEASES:?}/$r" ;; esac
  done
}

# ---------------------------------------------------------------------------------------------------------------
# commands

http_code() { # http_code <url>: the HTTP status on loopback (000 when nothing answers)
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$1" 2>/dev/null || true
}

coedit_probe() { # coedit_probe <method> <path>: from inside ONLYOFFICE to the relay; prints the HTTP status
  compose "$CURRENT" exec -T onlyoffice curl -s -o /dev/null -w '%{http_code}' --max-time 10 -X "$1" \
    "http://$DS_RELAY_IP:8789$2" 2>/dev/null || true
}

# One line per check, from loopback and the internal network (no certificate involved). 1 if anything failed.
health_report() {
  local s h code bad=0 app
  row() { printf '  %-44s %s\n' "$1" "$2"; [ "$3" = ok ] || bad=1; }
  for s in "${SERVICES[@]}"; do
    h=$(container_health "$s")
    row "container $s" "$h" "$([ "$h" = healthy ] && echo ok)"
  done
  if local_ok "$NEXTCLOUD_LOCAL/status.php" '"installed":true'; then row "Nextcloud" ok ok; else row "Nextcloud" FAILED x; fi
  if local_ok "$ONLYOFFICE_LOCAL/healthcheck" true; then row "ONLYOFFICE Docs" ok ok; else row "ONLYOFFICE Docs" FAILED x; fi
  if local_ok "$ONLYOFFICE_LOCAL/web-apps/apps/api/documents/api.js" DocsAPI; then row "ONLYOFFICE editor (api.js)" ok ok
  else row "ONLYOFFICE editor (api.js)" FAILED x; fi
  code=$(http_code "$FORGE_LOCAL/health")
  case $code in 200 | 401) row "Forge" ok ok ;; *) row "Forge" "FAILED (HTTP $code)" x ;; esac
  code=$(http_code "$DESK_LOCAL/api/v1/health")
  if [ "$code" = 200 ]; then row "Office tools (Desk)" ok ok; else row "Office tools (Desk)" "FAILED (HTTP $code)" x; fi
  # ONLYOFFICE -> relay -> Forge: an unsigned callback must reach Forge and be refused by it (403)
  code=$(coedit_probe POST /coedit/callback/ced_0)
  if [ "$code" = 403 ]; then row "co-editing callback (ONLYOFFICE -> Forge)" ok ok
  else row "co-editing callback (ONLYOFFICE -> Forge)" "FAILED (HTTP $code, want 403)" x; fi
  code=$(coedit_probe GET /health)
  if [ "$code" = 404 ]; then row "relay closed to other Forge routes" ok ok; else row "relay closed to other Forge routes" "FAILED (HTTP $code)" x; fi
  app=$(env_value "$OFFICE_ENV" FORGE_DESK_APP_PASSWORD)
  if [ -n "$app" ] && nc_auth_ok "$DESK_USER" "$app" "AI%20Workspace/"; then row "Office account sees $DESK_ROOT" ok ok
  else row "Office account sees $DESK_ROOT" FAILED x; fi
  if [ ! -e "$SEED_FILE" ]; then row "secrets in Forge's vault" ok ok; else row "secrets in Forge's vault" "PENDING ($SEED_FILE)" x; fi
  return "$bad"
}

# The end of an install: addresses, where each secret is kept (never the secret itself), health.
print_summary() {
  local host user ok=0
  host=$(env_value "$OFFICE_ENV" FORGE_OFFICE_HOST)
  user=$(env_value "$OFFICE_ENV" NEXTCLOUD_ADMIN_USER)
  cat <<EOF

================ Forge Office $(current_version) ================
Addresses
  Nextcloud (files, live co-editing):  https://$host/
  Forge (AI):                          https://$host:8443/
  ONLYOFFICE Docs (inside both):       https://$host/ds/
Secrets (root-only files on this server; not shown here)
  Nextcloud admin "$user" password:   $OFFICE_ENV  (NEXTCLOUD_ADMIN_PASSWORD)
      sudo grep '^NEXTCLOUD_ADMIN_PASSWORD=' $OFFICE_ENV
  Forge app token (for sign-in):       $FORGE_ENV  (APP_TOKEN)
      sudo grep '^APP_TOKEN=' $FORGE_ENV
Certificate to trust on each PC (Caddy's own CA):
  $DATA/caddy/caddy/pki/authorities/local/root.crt
Wired automatically
  live co-editing (relay $DS_RELAY_IP, JWT secret in ONLYOFFICE, Nextcloud and Forge's vault)
  Office tools for every team (Nextcloud user $DESK_USER, folder "$DESK_ROOT")
  memory, and the file index every 15 minutes (keyword search; embeddings off)
Health (loopback and the internal network)
EOF
  health_report || ok=1
  if [ "$ok" = 0 ]; then echo "All checks passed."; else echo "Some checks failed: see above, then: sudo forge-office status"; fi
  echo "==================================================="
  return 0
}

cmd_install() {
  DEFAULT_BUNDLE=$(dirname "$0")
  parse_bundle_args "$@"
  local b=$BUNDLE_DIR
  # Re-running install (after a failed first attempt) is safe: existing secrets and data are kept.
  if [ -L "$CURRENT" ]; then log "Already installed ($(current_version)): running install again, keeping data and secrets"; fi
  read_answers
  install -d -m 700 -o root -g root "$ETC"
  pin_release_key
  verify_bundle "$b" "$ACCEPT_TEST"
  grep -q 'VERSION_ID="24.04"' /etc/os-release || warn "this is not Ubuntu 24.04; continuing"
  install_docker "$b"
  make_folders
  write_env_files
  check_space /var/lib "$(du -sb "$b/images" | awk '{print $1 * 3}')"
  load_images "$b"
  local rel
  rel=$(stage_release "$b")
  switch_current "$rel"
  seed_onlyoffice_plugins "$rel"
  write_onlyoffice_config "$rel"
  log "Starting the stack"
  compose "$CURRENT" up -d --remove-orphans >&2
  wait_healthy || die "the stack did not become healthy; see: forge-office.sh status, docker logs forge-office-<service>-1"
  configure_nextcloud
  wire_office || die "could not wire the Office tools and co-editing into Forge (see above); running install again is safe"
  wait_healthy || die "not healthy after configuration"
  check_tls
  print_summary
}

# Load, switch and start a bundle's release on top of a running install. Every step is checked explicitly:
# errexit does not apply inside a function called as an `if` condition.
apply_release() { # apply_release <bundle-dir>
  local rel
  make_folders || return 1
  ensure_env_keys || return 1
  load_images "$1" || return 1
  rel=$(stage_release "$1") || return 1
  switch_current "$rel" || return 1
  seed_onlyoffice_plugins "$rel" || return 1
  write_onlyoffice_config "$rel" || return 1
  compose "$CURRENT" up -d --remove-orphans >&2 || return 1
  wait_healthy || return 1
  configure_nextcloud || return 1
  wire_office || return 1
  wait_healthy
}

cmd_update() {
  [ -L "$CURRENT" ] || die "not installed yet; use: forge-office.sh install <bundle-dir>"
  # The incoming bundle's own script never verifies itself: only the installed copy runs updates. The bundle's
  # script becomes the installed one only after verification (stage_release + switch_current).
  case $(realpath "$0") in
    "$RELEASES"/*) ;;
    *) die "run updates with the installed tool: sudo forge-office update [--accept-test-bundle] <bundle-dir>" ;;
  esac
  parse_bundle_args "$@"
  local b=$BUNDLE_DIR
  pin_release_key
  verify_bundle "$b" "$ACCEPT_TEST"
  local from to
  from=$(current_version)
  to=$(tr -d '[:space:]' <"$b/VERSION")
  log "Update $from -> $to"
  check_space /var/lib "$(du -sb "$b/images" | awk '{print $1 * 3}')"
  local backup
  if ! backup=$(do_backup); then
    compose "$CURRENT" up -d >&2 || true
    die "backup failed, update not started; $from is running again"
  fi
  if ! apply_release "$b"; then
    warn "update to $to failed: rolling back to $from from $backup"
    restore_backup "$backup" || die "ROLLBACK FAILED: see the output above; the backup is $backup"
    die "update to $to failed; rolled back to $from"
  fi
  prune_images
  check_tls
  log "Updated to $to (backup kept: $backup)"
  print_summary
}

cmd_backup() {
  local dir
  dir=$(do_backup)
  compose "$CURRENT" up -d >&2
  wait_healthy || warn "not healthy after the backup"
  log "Backup done: $dir"
}

cmd_rollback() {
  local dir=${1:-}
  [ -n "$dir" ] || dir=$(find "$BACKUPS" -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1)
  [ -n "$dir" ] || die "no backups in $BACKUPS"
  restore_backup "$dir"
}

print_status() {
  echo "Forge Office $(current_version)  (release folder: $(readlink -f "$CURRENT" 2>/dev/null || echo none))"
  [ -L "$CURRENT" ] || return 0
  health_report || true
  echo "Backups:"
  find "$BACKUPS" -mindepth 1 -maxdepth 1 -type d -printf '  %f\n' 2>/dev/null | sort
  df -h /srv /var/lib/docker 2>/dev/null | sed 's/^/  /'
}

cmd_uninstall() {
  local purge=0 yes=0 a ans what ids
  for a in "$@"; do
    case $a in
      --purge) purge=1 ;;
      --yes | -y) yes=1 ;;
      *) die "unknown option $a (uninstall [--purge] [--yes])" ;;
    esac
  done
  what="the Forge Office containers, team machines, forge-office images and the forge-office command"
  [ "$purge" = 0 ] || what="$what, AND ALL DATA, SETTINGS, SECRETS AND BACKUPS ($DATA, $FORGE_DATA, $ETC)"
  if [ "$yes" = 0 ]; then
    [ -t 0 ] || die "uninstall asks for confirmation on a terminal; add --yes to skip the question"
    printf 'This removes %s.\nType yes to continue: ' "$what" >&2
    read -r ans
    [ "$ans" = yes ] || die "cancelled; nothing was removed"
  fi
  if command -v docker >/dev/null 2>&1; then
    if [ -f "$CURRENT/compose.yaml" ] && [ -f "$OFFICE_ENV" ]; then
      log "Stopping and removing the stack"
      compose "$CURRENT" down --remove-orphans >&2 || warn "compose down failed; removing what is left"
    fi
    ids=$(docker ps -aq --filter label=forge.chat 2>/dev/null || true)
    if [ -n "$ids" ]; then
      log "Removing the team machines"
      # shellcheck disable=SC2086 # one id per word
      docker rm -f $ids >/dev/null || true
    fi
    docker network rm forge >/dev/null 2>&1 || true
    docker image ls --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep '^forge-office-' | while read -r a; do
      docker image rm -f "$a" >/dev/null 2>&1 || true
    done
  fi
  rm -f "$SBIN_LINK"
  rm -rf "${OPT:?}"
  if [ "$purge" = 1 ]; then
    rm -rf "${DATA:?}" "${FORGE_DATA:?}" "${ETC:?}"
    log "Forge Office removed, with all its data (Docker itself is still installed)"
  else
    log "Forge Office removed. Data, settings and secrets are kept in $DATA, $FORGE_DATA and $ETC: install again to"
    log "use them, or run uninstall --purge to delete them too (Docker itself is still installed)"
  fi
}

# One install, update, backup or rollback at a time: a second one waits for nothing and stops.
single() {
  install -d -m 700 "$ETC"
  exec 9>"$ETC/.lock"
  command -v flock >/dev/null 2>&1 || return 0
  flock -n 9 || die "another forge-office command is running"
}

main() {
  local cmd=${1:-}
  shift || true
  case $cmd in
    install | update | backup | rollback | uninstall) need_root; single ;;
  esac
  case $cmd in
    install) need_root; cmd_install "$@" ;;
    update) need_root; cmd_update "$@" ;;
    backup) need_root; cmd_backup ;;
    rollback) need_root; cmd_rollback "$@" ;;
    status) need_root; print_status ;;
    uninstall) need_root; cmd_uninstall "$@" ;;
    *) sed -n '2,29p' "$0" | sed 's/^# \{0,1\}//'; [ -z "$cmd" ] || exit 2 ;;
  esac
}

main "$@"

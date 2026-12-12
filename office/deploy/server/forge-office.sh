#!/usr/bin/env bash
# Forge Office server tool (Ubuntu 24.04 x86-64, no internet needed).
#
#   forge-office.sh install  <bundle-dir>   first install: Docker from the bundled .debs if missing, folders,
#                                           secrets, images, start, configure Nextcloud + ONLYOFFICE, health
#   forge-office.sh update   <bundle-dir>   verify sums, back up, load, start, health; rolls back on failure
#   forge-office.sh backup                  database dump + cold copy of every data folder
#   forge-office.sh rollback [backup-dir]   restore a backup (default: the newest) and the release it came from
#   forge-office.sh status                  version, containers, health, disk
#
# Run as root (sudo). install reads its answers as KEY=VALUE lines from standard input after a line
# FORGE-OFFICE-INPUT and up to a line END (what Install-ForgeOffice.ps1 sends; anything before the marker, such as
# a sudo password line, is ignored). Keys: HOST, MODEL_BASE_URL, MODEL_API_KEY, MODEL_PROVIDER (openai or
# anthropic). On a terminal without that input it asks. A blank model URL/key is fine: set them later in Forge's
# Settings screen.
#
# Secrets are written only to /etc/forge-office/office.env and /srv/forge/config/forge.env (root, mode 600).

set -Eeuo pipefail
umask 077

PROJECT=forge-office
OPT=/opt/forge-office
RELEASES=$OPT/releases
CURRENT=$OPT/current
ETC=/etc/forge-office
OFFICE_ENV=$ETC/office.env
FORGE_ENV=/srv/forge/config/forge.env
DATA=/srv/forge-office
BACKUPS=$DATA/backups
SHARED=$DATA/shared
KEEP_BACKUPS=${FO_KEEP_BACKUPS:-3}
HEALTH_TIMEOUT=${FO_HEALTH_TIMEOUT:-900}
# Folders a backup copies (cold, with the stack stopped) and a rollback restores.
DATA_PATHS=(srv/forge srv/forge-office/nextcloud srv/forge-office/nextcloud-db srv/forge-office/onlyoffice
  srv/forge-office/onlyoffice-plugins srv/forge-office/shared srv/forge-office/caddy etc/forge-office)

log() { printf '==> %s\n' "$*" >&2; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

need_root() { [ "$(id -u)" -eq 0 ] || die "run as root: sudo $0 <command>"; }

current_version() { [ -f "$CURRENT/VERSION" ] && tr -d '[:space:]' <"$CURRENT/VERSION" || true; }

compose() { # compose <release-dir> args...
  local dir=$1; shift
  docker compose --project-name "$PROJECT" --env-file "$OFFICE_ENV" -f "$dir/compose.yaml" "$@"
}

occ() { compose "$CURRENT" exec -T -u www-data nextcloud php occ "$@"; }

env_value() { # env_value <file> <KEY>
  sed -n "s/^$2=//p" "$1" | tail -n 1
}

random_secret() { head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "${1:-32}"; }

# ---------------------------------------------------------------------------------------------------------------
# bundle checks

verify_bundle() { # verify_bundle <bundle-dir>
  local b=$1
  [ -f "$b/SHA256SUMS" ] && [ -f "$b/VERSION" ] && [ -f "$b/compose.yaml" ] || die "$b is not a Forge Office bundle"
  log "Checking SHA-256 of every file in $b"
  (cd "$b" && sha256sum --check --strict --quiet SHA256SUMS) || die "checksum mismatch: the bundle is damaged or was changed"
  # every file is listed (nothing slipped in), apart from the checksum list and its signature
  local unlisted
  unlisted=$(cd "$b" && find . -type f ! -name SHA256SUMS ! -name SHA256SUMS.sig ! -name SIGNING -printf '%P\n' |
    sort | comm -23 - <(sed -E 's/^[0-9a-f]{64}  //' SHA256SUMS | sort))
  [ -z "$unlisted" ] || die "files not in SHA256SUMS: $unlisted"
  if [ -f "$ETC/allowed_signers" ]; then
    [ -f "$b/SHA256SUMS.sig" ] || die "$ETC/allowed_signers is set up, but the bundle carries no SHA256SUMS.sig"
    ssh-keygen -Y verify -f "$ETC/allowed_signers" -I forge-office-release -n forge-office-bundle \
      -s "$b/SHA256SUMS.sig" <"$b/SHA256SUMS" >/dev/null || die "release signature does not verify"
    log "Release signature verified"
  else
    log "Signature not checked (no $ETC/allowed_signers); bundle signing: $(cat "$b/SIGNING" 2>/dev/null || echo none)"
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
    read -r -p "LAN address or host name of this server (what people type in the browser): " HOST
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
  ln -sfn "$CURRENT/forge-office.sh" /usr/local/sbin/forge-office
}

# Built-in ONLYOFFICE plugins come from the image; the folder is a bind mount over sdkjs-plugins, so it is
# refreshed from each release's image, and the bundle's own plugins (Forge AI) are copied in beside them.
seed_onlyoffice_plugins() { # seed_onlyoffice_plugins <release-dir>
  local rel=$1 v tmp
  v=$(tr -d '[:space:]' <"$rel/VERSION")
  tmp=$(mktemp -d)
  docker run --rm --entrypoint tar "forge-office-onlyoffice:$v" -C /var/www/onlyoffice/documentserver/sdkjs-plugins -cf - . |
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

# Plugins shipped in the bundle start with every editor: their GUIDs go into ONLYOFFICE's autostart list.
register_onlyoffice_plugins() {
  local guids=() p g
  for p in "$CURRENT"/onlyoffice-plugins/*/config.json; do
    [ -f "$p" ] || continue
    g=$(sed -n 's/.*"guid"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$p" | head -n 1)
    [ -n "$g" ] && guids+=("\"$g\"")
  done
  [ "${#guids[@]}" -gt 0 ] || return 0
  local list
  list=$(IFS=,; echo "${guids[*]}")
  compose "$CURRENT" exec -T onlyoffice sh -c "json -q -I -f /etc/onlyoffice/documentserver/local.json \
    -e 'this.services=this.services||{};this.services.CoAuthoring=this.services.CoAuthoring||{};this.services.CoAuthoring.plugins={uri:\"/sdkjs-plugins\",autostart:[$list]}' \
    && supervisorctl restart ds:docservice >/dev/null" || warn "could not register the ONLYOFFICE plugins for autostart"
}

# Nextcloud side, idempotent: offline mode, ONLYOFFICE connector, the "AI Workspace" external storage.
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
  occ config:system:set maintenance_window_start --type=integer --value=1 >/dev/null

  # ONLYOFFICE connector from the bundle (the app store is unreachable)
  local tgz
  tgz=$(find "$CURRENT/apps" -name 'onlyoffice*.tar.gz' | head -n 1)
  if [ -n "$tgz" ]; then
    local want have
    want=$(tar -xzOf "$tgz" onlyoffice/appinfo/info.xml | sed -n 's:.*<version>\(.*\)</version>.*:\1:p' | head -n 1)
    have=$(sed -n 's:.*<version>\(.*\)</version>.*:\1:p' "$DATA/nextcloud/custom_apps/onlyoffice/appinfo/info.xml" 2>/dev/null | head -n 1 || true)
    if [ "$want" != "$have" ]; then
      log "Installing the ONLYOFFICE connector $want"
      rm -rf "$DATA/nextcloud/custom_apps/onlyoffice"
      tar -xzf "$tgz" -C "$DATA/nextcloud/custom_apps"
      chown -R 33:33 "$DATA/nextcloud/custom_apps/onlyoffice"
      [ -z "$have" ] || occ upgrade
    fi
    occ app:enable onlyoffice >/dev/null
    occ config:app:set onlyoffice DocumentServerUrl --value="https://$host/ds/" >/dev/null
    occ config:app:set onlyoffice DocumentServerInternalUrl --value="http://onlyoffice/" >/dev/null
    occ config:app:set onlyoffice StorageUrl --value="http://nextcloud/" >/dev/null
    occ config:app:set onlyoffice jwt_secret --value="$jwt" >/dev/null
    occ config:app:set onlyoffice jwt_header --value=Authorization >/dev/null
    occ onlyoffice:documentserver --check || warn "ONLYOFFICE check failed (see above); documents may not open"
  else
    warn "no ONLYOFFICE connector in this release (apps/onlyoffice*.tar.gz)"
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
# health

container_health() { # container_health <service>
  local id
  id=$(compose "$CURRENT" ps -q "$1" 2>/dev/null || true)
  [ -n "$id" ] || { echo missing; return; }
  docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id"
}

https_ok() { # https_ok <port> <path> <pattern>
  local host
  host=$(env_value "$OFFICE_ENV" FORGE_OFFICE_HOST)
  curl -sS --max-time 15 --cacert "$DATA/caddy/caddy/pki/authorities/local/root.crt" --resolve "$host:$1:127.0.0.1" "https://$host:$1$2" 2>/dev/null | grep -q "$3"
}

wait_healthy() {
  local services=(caddy forge-server nextcloud-db redis nextcloud onlyoffice) deadline s h bad
  deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
  log "Waiting for the services to report healthy (up to ${HEALTH_TIMEOUT}s)"
  while :; do
    bad=""
    for s in "${services[@]}"; do
      h=$(container_health "$s")
      [ "$h" = healthy ] || bad="$bad $s=$h"
    done
    if [ -z "$bad" ]; then
      if https_ok 443 /status.php '"installed":true' && https_ok 443 /ds/healthcheck true && https_ok 8443 /app/ '<'; then
        log "Healthy: Nextcloud, ONLYOFFICE and Forge answer through Caddy"
        return 0
      fi
      bad=" https"
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      warn "not healthy:$bad"
      compose "$CURRENT" ps >&2 || true
      return 1
    fi
    sleep 10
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
  [ -f "$dir/data.tar" ] && [ -f "$dir/VERSION" ] || die "$dir is not a backup"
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

print_access() {
  local host user pw token
  host=$(env_value "$OFFICE_ENV" FORGE_OFFICE_HOST)
  user=$(env_value "$OFFICE_ENV" NEXTCLOUD_ADMIN_USER)
  pw=$(env_value "$OFFICE_ENV" NEXTCLOUD_ADMIN_PASSWORD)
  token=$(env_value "$FORGE_ENV" APP_TOKEN)
  cat <<EOF

================ Forge Office $(current_version) is running ================
Nextcloud (files, live co-editing):  https://$host/
  admin user: $user
  admin password: $pw
Forge (AI):                          https://$host:8443/
  app token (paste it at sign-in): $token
Certificate to trust on each PC (Caddy's own CA):
  $DATA/caddy/caddy/pki/authorities/local/root.crt
Write the passwords down now; they are kept only in root-only files on this server
($OFFICE_ENV, $FORGE_ENV).
===================================================================
EOF
}

cmd_install() {
  local b=${1:-}
  [ -n "$b" ] || die "usage: forge-office.sh install <bundle-dir>"
  b=$(realpath "$b")
  # Re-running install (after a failed first attempt) is safe: existing secrets and data are kept.
  if [ -L "$CURRENT" ]; then log "Already installed ($(current_version)): running install again, keeping data and secrets"; fi
  read_answers
  verify_bundle "$b"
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
  log "Starting the stack"
  compose "$CURRENT" up -d --remove-orphans >&2
  wait_healthy || die "the stack did not become healthy; see: forge-office.sh status, docker logs forge-office-<service>-1"
  configure_nextcloud
  register_onlyoffice_plugins
  wait_healthy || die "not healthy after configuration"
  print_access
}

# Load, switch and start a bundle's release on top of a running install. Every step is checked explicitly:
# errexit does not apply inside a function called as an `if` condition.
apply_release() { # apply_release <bundle-dir>
  local rel
  load_images "$1" || return 1
  rel=$(stage_release "$1") || return 1
  switch_current "$rel" || return 1
  seed_onlyoffice_plugins "$rel" || return 1
  compose "$CURRENT" up -d --remove-orphans >&2 || return 1
  wait_healthy || return 1
  configure_nextcloud || return 1
  register_onlyoffice_plugins || return 1
  wait_healthy
}

cmd_update() {
  local b=${1:-}
  [ -n "$b" ] || die "usage: forge-office.sh update <bundle-dir>"
  b=$(realpath "$b")
  [ -L "$CURRENT" ] || die "not installed yet; use: forge-office.sh install <bundle-dir>"
  verify_bundle "$b"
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
  log "Updated to $to (backup kept: $backup)"
  print_status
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
  local s
  for s in caddy forge-server nextcloud nextcloud-db redis onlyoffice; do printf '  %-14s %s\n' "$s" "$(container_health "$s")"; done
  echo "Backups:"
  find "$BACKUPS" -mindepth 1 -maxdepth 1 -type d -printf '  %f\n' 2>/dev/null | sort
  df -h /srv /var/lib/docker 2>/dev/null | sed 's/^/  /'
}

main() {
  local cmd=${1:-}
  shift || true
  case $cmd in
    install) need_root; cmd_install "$@" ;;
    update) need_root; cmd_update "$@" ;;
    backup) need_root; cmd_backup ;;
    rollback) need_root; cmd_rollback "$@" ;;
    status) need_root; print_status ;;
    *) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; [ -z "$cmd" ] || exit 2 ;;
  esac
}

main "$@"

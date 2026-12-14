#!/usr/bin/env bash
# Build the Forge Office offline bundle on a Mac (or Linux): the same folder Build-Bundle.ps1 makes.
#
#   bash office/deploy/bundle/build-bundle.sh [--out DIR] [--version X.Y.Z] [--skip-build] [--skip-debs]
#
# Needs Docker Desktop (buildx; on Apple Silicon the images are built and pulled for linux/amd64, the server's
# platform), curl, gzip, tar, ssh-keygen and git. Works with macOS's bash 3.2 and from zsh (run it with bash).
# No jq or python: the app store JSON is read with PHP inside the bundled Nextcloud image.
#
# Output: DIR/forge-office-<version>/ (default DIR: dist/office-bundle in the repository), holding
#   images/   server, workspace, desk (built here); caddy, postgres, redis, nextcloud, onlyoffice (pinned by
#             digest, the same pins as Build-Bundle.ps1) as docker-save .tar.gz files
#   debs/     Docker Engine + Compose for Ubuntu 24.04 amd64, checked against Docker's Packages index
#   apps/     the ONLYOFFICE connector and External sites apps for the bundled Nextcloud
#   compose.yaml, caddy/Caddyfile(.coedit), forge-office.sh, README.md, windows/*.ps1, onlyoffice-plugins/
#   VERSION, manifest.json, SHA256SUMS, an ephemeral test signature (SIGNING says unsigned-test)
# Then: copy the folder to the server and run   sudo bash forge-office-<version>/forge-office.sh install --accept-test-bundle

set -euo pipefail

CADDY_IMAGE='caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0'
POSTGRES_IMAGE='postgres:17.12-bookworm@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7'
REDIS_IMAGE='redis:7.4.12-bookworm@sha256:6b645a37f49b0546582468706b32e71a8b7fbb5ba4583d0f9e27a8004716b738'
NEXTCLOUD_IMAGE='nextcloud:35.0.4-apache@sha256:44580008a8e335bcaff0d0c4342e011389576b84c8593d01c1f335c158520447'
ONLYOFFICE_IMAGE='onlyoffice/documentserver:9.4.0@sha256:e3da62a847b9a5d51a11f73cfea1d9c13c3be3809614490d4edddcf01dcf919b'
PLATFORM=linux/amd64
NAMESPACE=forge-office-bundle
DOCKER_DEBS_BASE=${FO_DOCKER_DEBS_BASE:-https://download.docker.com/linux/ubuntu}
APP_STORE=${FO_APP_STORE:-https://apps.nextcloud.com/api/v1/platform}
WANTED_DEBS="containerd.io docker-ce docker-ce-cli docker-buildx-plugin docker-compose-plugin"

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
DEPLOY=$REPO/office/deploy

step() { printf '==> %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

sha256() { # sha256 <file>: the hex digest (shasum on macOS, sha256sum on Linux)
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi
}

json_str() { # json_str <text>: a JSON string literal
  printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"
}

# Newest version of each wanted package in a Packages index: "package|version|filename|sha256" lines.
pick_debs() { # pick_debs <Packages-file>
  local all p
  all=$(awk '
    /^Package: /  { p = $2 }
    /^Version: /  { v = $2 }
    /^Filename: / { f = $2 }
    /^SHA256: /   { h = $2 }
    /^$/ { if (p != "") print p "|" v "|" f "|" h; p = v = f = h = "" }
    END  { if (p != "") print p "|" v "|" f "|" h }' "$1")
  for p in $WANTED_DEBS; do
    printf '%s\n' "$all" | awk -F'|' -v p="$p" '$1 == p' | sort -t'|' -k2,2V | tail -n 1 | grep . ||
      die "Docker package $p not found in the repository index"
  done
}

# The newest compatible release of a Nextcloud app from the app store JSON: "version url".
app_release() { # app_release <apps.json> <id>
  docker run --rm --platform "$PLATFORM" --entrypoint php -e APP_ID="$2" -v "$(dirname "$1"):/w:ro" \
    "forge-office-nextcloud:$VERSION" -r '
      foreach (json_decode(file_get_contents("/w/apps.json"), true) as $a) {
        if ($a["id"] === getenv("APP_ID") && !empty($a["releases"])) {
          echo $a["releases"][0]["version"], " ", $a["releases"][0]["download"], "\n"; exit(0);
        }
      }
      exit(1);'
}

OUT="" VERSION="" SKIP_BUILD=0 SKIP_DEBS=0
while [ $# -gt 0 ]; do
  case $1 in
    --out) OUT=$2; shift ;;
    --version) VERSION=$2; shift ;;
    --skip-build) SKIP_BUILD=1 ;;
    --skip-debs) SKIP_DEBS=1 ;;
    -h | --help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $1" ;;
  esac
  shift
done
[ -n "$VERSION" ] || VERSION=$(tr -d '[:space:]' <"$REPO/office/VERSION")
printf '%s' "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$' || die "bad version: $VERSION"
[ -n "$OUT" ] || OUT=$REPO/dist/office-bundle
COMMIT=$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown)
for tool in docker curl gzip tar ssh-keygen awk sed sort; do command -v "$tool" >/dev/null 2>&1 || die "$tool is needed"; done
docker info >/dev/null 2>&1 || die "Docker is not running (start Docker Desktop)"

# Files that run on Linux must have LF line endings.
crlf=$(find "$DEPLOY" "$REPO/server/deploy" -type f \( -name '*.sh' -o -name '*.yaml' -o -name '*.yml' -o -name '*.mjs' \
  -o -name '*.json' -o -name '*.conf' -o -name 'Caddyfile*' -o -name '*Dockerfile*' \) -exec grep -l "$(printf '\r')" {} + 2>/dev/null || true)
[ -z "$crlf" ] || die "these files have Windows (CRLF) line endings: $crlf"

mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
NAME=forge-office-$VERSION
B=$OUT/$NAME
rm -rf "$B"
mkdir -p "$B/images" "$B/caddy" "$B/apps" "$B/windows"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# ---- images
if [ "$SKIP_BUILD" = 0 ]; then
  step "build forge-server"
  docker buildx build --platform "$PLATFORM" --load -f "$DEPLOY/images/forge-server.Dockerfile" \
    --build-context "support=$DEPLOY/images/support" -t "forge-office-server:$VERSION" "$REPO/server"
  step "build forge-workspace (team machines)"
  docker buildx build --platform "$PLATFORM" --load -f "$REPO/server/deploy/workspace.Dockerfile" \
    -t "forge-office-workspace:$VERSION" "$REPO/server/deploy"
  step "build forge-desk (Office tools, file index)"
  docker buildx build --platform "$PLATFORM" --load -f "$REPO/office/desk/docker/desk-api.Dockerfile" \
    -t "forge-office-desk:$VERSION" "$REPO/office/desk"
fi
IMAGES_JSON=""
add_image() { # add_image <name> <source> <id>
  IMAGES_JSON="$IMAGES_JSON${IMAGES_JSON:+,}{\"name\":$(json_str "$1"),\"source\":$(json_str "$2"),\"ref\":\"forge-office-$1:$VERSION\",\"file\":\"images/$1.tar.gz\",\"id\":$(json_str "$3")}"
}
for pair in "caddy=$CADDY_IMAGE" "postgres=$POSTGRES_IMAGE" "redis=$REDIS_IMAGE" "nextcloud=$NEXTCLOUD_IMAGE" "onlyoffice=$ONLYOFFICE_IMAGE"; do
  name=${pair%%=*} src=${pair#*=}
  printf '%s' "$src" | grep -Eq '@sha256:[0-9a-f]{64}$' || die "$name image is not pinned by digest: $src"
  step "pull $src"
  docker pull --platform "$PLATFORM" "$src" >/dev/null
  docker tag "$src" "forge-office-$name:$VERSION"
done
for pair in "server=built from server/" "workspace=built from server/deploy/workspace.Dockerfile" \
  "desk=built from office/desk/docker/desk-api.Dockerfile" "caddy=$CADDY_IMAGE" "postgres=$POSTGRES_IMAGE" \
  "redis=$REDIS_IMAGE" "nextcloud=$NEXTCLOUD_IMAGE" "onlyoffice=$ONLYOFFICE_IMAGE"; do
  name=${pair%%=*} src=${pair#*=}
  ref=forge-office-$name:$VERSION
  step "save $ref"
  docker save "$ref" | gzip -1 >"$B/images/$name.tar.gz"
  add_image "$name" "$src" "$(docker image inspect -f '{{.Id}}' "$ref")"
done

# ---- Nextcloud apps matching the bundled Nextcloud
NC_VERSION=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "forge-office-nextcloud:$VERSION" |
  sed -n 's/^NEXTCLOUD_VERSION=//p' | head -n 1)
[ -n "$NC_VERSION" ] || die "cannot read NEXTCLOUD_VERSION from the Nextcloud image"
step "Nextcloud apps for $NC_VERSION (ONLYOFFICE connector, External sites)"
curl -fsSL "$APP_STORE/$NC_VERSION/apps.json" -o "$TMP/apps.json"
APPS_JSON=""
for id in onlyoffice external; do
  rel=$(app_release "$TMP/apps.json" "$id") || die "no release of the Nextcloud app $id for Nextcloud $NC_VERSION"
  ver=${rel%% *} url=${rel#* }
  curl -fsSL "$url" -o "$B/apps/$id.tar.gz"
  tar -tzf "$B/apps/$id.tar.gz" | grep -Eq "^(\./)?$id/appinfo/info\.xml$" ||
    die "downloaded archive for $id does not contain $id/appinfo/info.xml"
  APPS_JSON="$APPS_JSON${APPS_JSON:+,}$(json_str "$id"):{\"version\":$(json_str "$ver"),\"source\":$(json_str "$url"),\"file\":\"apps/$id.tar.gz\"}"
done

# ---- Docker Engine packages
DEBS_JSON=""
if [ "$SKIP_DEBS" = 0 ]; then
  step "Docker Engine packages (Ubuntu 24.04 amd64)"
  mkdir -p "$B/debs"
  curl -fsSL "$DOCKER_DEBS_BASE/dists/noble/stable/binary-amd64/Packages" -o "$TMP/Packages"
  pick_debs "$TMP/Packages" >"$TMP/debs.txt"
  while IFS='|' read -r pkg ver file hash; do
    dest=$B/debs/$(basename "$file")
    curl -fsSL "$DOCKER_DEBS_BASE/$file" -o "$dest"
    [ "$(sha256 "$dest")" = "$(printf '%s' "$hash" | tr 'A-F' 'a-f')" ] || die "checksum mismatch for $dest"
    DEBS_JSON="$DEBS_JSON${DEBS_JSON:+,}{\"package\":$(json_str "$pkg"),\"version\":$(json_str "$ver"),\"file\":\"debs/$(basename "$file")\"}"
  done <"$TMP/debs.txt"
fi

# ---- Forge AI plugin for ONLYOFFICE
PLUGINS_JSON=""
if [ -f "$REPO/office/onlyoffice-plugin/forge-ai/config.json" ]; then
  step "ONLYOFFICE plugin forge-ai"
  mkdir -p "$B/onlyoffice-plugins"
  cp -R "$REPO/office/onlyoffice-plugin/forge-ai" "$B/onlyoffice-plugins/forge-ai"
  printf '%s\n%s\n' "// Written by build-bundle.sh: Forge's live-sheet bridge is at <same origin>/livesheet (Caddy)." \
    'window.FORGE_BASE = "";' >"$B/onlyoffice-plugins/forge-ai/settings.js"
  PLUGINS_JSON='"forge-ai"'
fi

# ---- compose, Caddy, scripts
grep -q __VERSION__ "$DEPLOY/compose.yaml" || die "compose.yaml has no __VERSION__ placeholder"
sed "s/__VERSION__/$VERSION/g" "$DEPLOY/compose.yaml" >"$B/compose.yaml"
cp "$DEPLOY/caddy/Caddyfile" "$DEPLOY/caddy/Caddyfile.coedit" "$B/caddy/"
cp "$DEPLOY/server/forge-office.sh" "$B/forge-office.sh"
chmod 755 "$B/forge-office.sh"
cp "$DEPLOY/README.md" "$B/README.md"
cp "$DEPLOY"/windows/*.ps1 "$B/windows/"
printf '%s\n' "$VERSION" >"$B/VERSION"

# ---- manifest
cat >"$B/manifest.json" <<EOF
{
  "format": "forge-office-bundle/2",
  "version": $(json_str "$VERSION"),
  "commit": $(json_str "$COMMIT"),
  "built_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "built_by": "build-bundle.sh",
  "target": {"os": "ubuntu-24.04", "arch": "amd64"},
  "images": [$IMAGES_JSON],
  "components": {"nextcloud": $(json_str "$NC_VERSION"), "nextcloud_apps": {$APPS_JSON}, "onlyoffice_plugins": [$PLUGINS_JSON]},
  "docker_debs": [$DEBS_JSON]
}
EOF

# ---- SHA256SUMS over every file, sorted by path (sha256sum -c format)
step "SHA256SUMS"
(
  cd "$B"
  find . -type f ! -name SHA256SUMS ! -name SHA256SUMS.sig ! -name SIGNING | sed 's|^\./||' | LC_ALL=C sort |
    while IFS= read -r f; do printf '%s  %s\n' "$(sha256 "$f")" "$f"; done
) >"$TMP/SHA256SUMS"
mv "$TMP/SHA256SUMS" "$B/SHA256SUMS"

# ---- ephemeral test signature (release signatures come from the tag-only CI job)
key=$TMP/forge-office-test
if ssh-keygen -q -t ed25519 -N '' -C 'forge-office-test (ephemeral, not a release key)' -f "$key" &&
  ssh-keygen -q -Y sign -f "$key" -n "$NAMESPACE" "$B/SHA256SUMS" 2>/dev/null; then
  fp=$(ssh-keygen -l -E sha256 -f "$key" | awk '{print $2}')
  printf 'unsigned-test %s\n' "$fp" >"$B/SIGNING"
  printf 'forge-office-test namespaces="%s" %s\n' "$NAMESPACE" "$(ssh-keygen -y -f "$key")" >"$OUT/$NAME.test_allowed_signers"
else
  rm -f "$B/SHA256SUMS.sig"
  printf 'unsigned-test none\n' >"$B/SIGNING"
fi

size=$(du -sm "$B" | awk '{print $1}')
step "bundle ready: $B ($size MB, signing: unsigned-test)"
cat >&2 <<EOF

Next:
  scp -r "$B" <user>@<server>:
  ssh -t <user>@<server> sudo bash $NAME/forge-office.sh install --accept-test-bundle
EOF

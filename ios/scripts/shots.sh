#!/usr/bin/env bash
# Screenshots of every screen of the iPhone app, in light and dark, against a fresh demo server with realistic
# content (server/scripts/demo-server.sh). Debug build only: it signs in and opens each screen with launch
# arguments (Forge/App/DebugLaunch.swift), never touching the Keychain or a real server.
#
#   ios/scripts/shots.sh [OUT_DIR] [--video] [--routes "chats chat-team …"] [--light | --dark]
#
#   OUT_DIR    where the PNGs go (default: $TMPDIR/forge-shots); files are <route>-<light|dark>.png
#   --video    also record a short scripted tour (tour-light.mp4)
#   --routes   only these screens
#   SHOTS_WAIT seconds to wait for a screen's content before the screenshot (default 4)
#   SHOTS_DEVICE device type to use (default: iPhone 17 Pro, else the newest iPhone the runtime has)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT=""
VIDEO=0
MODES="light dark"
ROUTES="login chats chat-team chat-solo team-settings runs run goals automations memory library library-page machine activity build more bots bot learning skills settings"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --video) VIDEO=1 ;;
    --routes) ROUTES="$2"; shift ;;
    --light) MODES="light" ;;
    --dark) MODES="dark" ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) OUT="$1" ;;
  esac
  shift
done
OUT="${OUT:-${TMPDIR:-/tmp}/forge-shots}"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
WAIT="${SHOTS_WAIT:-4}"
BUNDLE=com.example.forge.app
DERIVED="${TMPDIR:-/tmp}/forge-shots-build"

log() { printf '\033[1m▸ %s\033[0m\n' "$*" >&2; }

# ---- the demo server ----
log "Starting a demo server"
DEMO_ENV="$("$ROOT/server/scripts/demo-server.sh" --detach)"
eval "$(grep '^FORGE_DEMO_' <<<"$DEMO_ENV")"
trap 'kill "$FORGE_DEMO_PID" 2>/dev/null || true' EXIT
log "Demo server on $FORGE_DEMO_URL (data: $FORGE_DEMO_DIR)"

# ---- build ----
log "Generating the Xcode project"
(cd "$ROOT/ios" && xcodegen generate --quiet)
log "Building Debug for the simulator"
xcodebuild -project "$ROOT/ios/Forge.xcodeproj" -scheme Forge -configuration Debug \
  -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath "$DERIVED" CODE_SIGNING_ALLOWED=NO -quiet build
APP="$DERIVED/Build/Products/Debug-iphonesimulator/Forge.app"

# ---- a simulator ----
read -r RUNTIME DEVTYPE DEVNAME < <(xcrun simctl list -j runtimes devicetypes | python3 -c '
import json, os, sys
d = json.load(sys.stdin)
rts = [r for r in d["runtimes"] if r.get("isAvailable") and r.get("platform", "iOS") == "iOS" and "iOS" in r["name"]]
if not rts: sys.exit("no iOS simulator runtime installed (Xcode > Settings > Components)")
rt = sorted(rts, key=lambda r: [int(x) for x in r["version"].split(".")])[-1]
names = {t["name"]: t["identifier"] for t in rt.get("supportedDeviceTypes", d["devicetypes"])}
want = os.environ.get("SHOTS_DEVICE", "iPhone 17 Pro")
if want not in names:
    phones = [t for t in rt.get("supportedDeviceTypes", d["devicetypes"]) if t.get("productFamily") == "iPhone" or t["name"].startswith("iPhone")]
    want = phones[-1]["name"]
print(rt["identifier"], names[want], want.replace(" ", "_"))
')
DEVNAME="${DEVNAME//_/ }"
UDID="$(xcrun simctl list -j devices | python3 -c '
import json, sys
rt, name = sys.argv[1], "Forge shots (" + sys.argv[2] + ")"
for d in json.load(sys.stdin)["devices"].get(rt, []):
    if d["name"] == name and d.get("isAvailable", True): print(d["udid"]); break
' "$RUNTIME" "$DEVNAME")"
if [[ -z "$UDID" ]]; then
  log "Creating a simulator: $DEVNAME"
  UDID="$(xcrun simctl create "Forge shots ($DEVNAME)" "$DEVTYPE" "$RUNTIME")"
fi
log "Booting $DEVNAME ($UDID)"
xcrun simctl boot "$UDID" 2>/dev/null || true
xcrun simctl bootstatus "$UDID" -b >/dev/null
xcrun simctl status_bar "$UDID" override --time 9:41 --dataNetwork wifi --wifiMode active --wifiBars 3 \
  --cellularMode active --cellularBars 4 --operatorName "" --batteryState charged --batteryLevel 100
xcrun simctl uninstall "$UDID" "$BUNDLE" 2>/dev/null || true
xcrun simctl install "$UDID" "$APP"

launch() { # route, extra args…
  local route="$1"; shift
  xcrun simctl terminate "$UDID" "$BUNDLE" 2>/dev/null || true
  if [[ "$route" == login ]]; then
    xcrun simctl launch "$UDID" "$BUNDLE" -ForgeRoute login "$@" >/dev/null
  else
    xcrun simctl launch "$UDID" "$BUNDLE" -ForgeServer "$FORGE_DEMO_URL" -ForgeToken "$FORGE_DEMO_TOKEN" -ForgeRoute "$route" "$@" >/dev/null
  fi
}

# ---- screenshots ----
for mode in $MODES; do
  xcrun simctl ui "$UDID" appearance "$mode"
  for route in $ROUTES; do
    launch "$route"
    sleep "$WAIT"
    xcrun simctl io "$UDID" screenshot --type=png "$OUT/$route-$mode.png" >/dev/null 2>&1
    log "$route ($mode)"
  done
done

# ---- a short tour, on video ----
if [[ $VIDEO == 1 ]]; then
  xcrun simctl ui "$UDID" appearance light
  xcrun simctl terminate "$UDID" "$BUNDLE" 2>/dev/null || true
  xcrun simctl io "$UDID" recordVideo --codec=h264 --force "$OUT/tour-light.mp4" >/dev/null 2>&1 &
  REC=$!
  sleep 1
  xcrun simctl launch "$UDID" "$BUNDLE" -ForgeServer "$FORGE_DEMO_URL" -ForgeToken "$FORGE_DEMO_TOKEN" -ForgeTour 1 >/dev/null
  sleep 24
  kill -INT "$REC"
  wait "$REC" 2>/dev/null || true
  log "tour-light.mp4"
fi

xcrun simctl terminate "$UDID" "$BUNDLE" 2>/dev/null || true
log "Done: $OUT"

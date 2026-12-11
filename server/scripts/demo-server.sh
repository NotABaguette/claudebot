#!/usr/bin/env bash
# A fresh local Forge server filled with demo content (scripts/demo-seed.ts), for screenshots and design passes.
#
#   scripts/demo-server.sh            # runs until Ctrl-C
#   scripts/demo-server.sh --detach   # leaves it running and prints how to reach and stop it
#
# Everything is throwaway: a new temp data dir, a fixed demo app token, 127.0.0.1 on a free port, no Docker
# (commands run in the team folder), no Telegram, no config file from /etc. Nothing real is read or sent.
# Bots answer through a fake model on 127.0.0.1 (scripts/demo-agent.mjs: streamed Markdown replies, sometimes a
# bash step), with no network and no key; it stops with the server. FORGE_DEMO_MODEL=off keeps them silent.
# Prints (and writes to $FORGE_DEMO_DIR/demo.env): FORGE_DEMO_URL, FORGE_DEMO_TOKEN, FORGE_DEMO_PID, FORGE_DEMO_DIR.
set -euo pipefail

cd "$(dirname "$0")/.."
detach=0
[[ "${1:-}" == "--detach" ]] && detach=1

TOKEN="${FORGE_DEMO_TOKEN:-demo-token-0123456789abcdef}"
DATA="$(mktemp -d "${TMPDIR:-/tmp}/forge-demo.XXXXXX")"
freeport() { node -e 'const s=require("net").createServer();s.listen(0,"127.0.0.1",()=>{console.log(s.address().port);s.close()})'; }
PORT="${FORGE_DEMO_PORT:-$(freeport)}"
MODEL_ENV=()
if [[ "${FORGE_DEMO_MODEL:-on}" != "off" ]]; then
  APORT="$(freeport)"
  MODEL_ENV=(MODEL_BASE_URL="http://127.0.0.1:${APORT}" MODEL_API_KEY="demo-model-key")
fi
URL="http://127.0.0.1:${PORT}"

[[ -d node_modules ]] || npm ci --no-audit --no-fund >/dev/null

# a clean environment: only what the demo needs (no keys or tokens from your shell)
env -i PATH="$PATH" HOME="$HOME" TMPDIR="${TMPDIR:-/tmp}" TZ="${TZ:-Europe/London}" \
  APP_TOKEN="$TOKEN" \
  FORGE_DATA_DIR="$DATA" \
  FORGE_ENV_FILE="$DATA/forge.env" \
  FORGE_RUNTIME=local \
  FORGE_HOST=127.0.0.1 \
  FORGE_PORT="$PORT" \
  FORGE_INTERNAL_PORT=0 \
  FORGE_AGENT_BIN=/usr/bin/false \
  ${MODEL_ENV[@]+"${MODEL_ENV[@]}"} \
  node --experimental-strip-types --no-warnings src/main.ts >"$DATA/server.log" 2>&1 &
PID=$!
# the fake model exits by itself when the server does
if [[ ${#MODEL_ENV[@]} -gt 0 ]]; then
  env -i PATH="$PATH" node scripts/demo-agent.mjs --port "$APORT" --parent "$PID" </dev/null >"$DATA/model.log" 2>&1 &
fi

stop() { kill "$PID" 2>/dev/null || true; }
for _ in $(seq 1 100); do
  curl -fsS -H "authorization: Bearer $TOKEN" "$URL/health" >/dev/null 2>&1 && break
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "the demo server didn't start:" >&2
    cat "$DATA/server.log" >&2
    exit 1
  fi
  sleep 0.2
done

if ! FORGE_URL="$URL" APP_TOKEN="$TOKEN" FORGE_DATA_DIR="$DATA" node --experimental-strip-types --no-warnings scripts/demo-seed.ts; then
  stop
  echo "seeding failed; server log: $DATA/server.log" >&2
  exit 1
fi

cat >"$DATA/demo.env" <<EOF
FORGE_DEMO_URL=$URL
FORGE_DEMO_TOKEN=$TOKEN
FORGE_DEMO_PID=$PID
FORGE_DEMO_DIR=$DATA
EOF
cat "$DATA/demo.env"

if [[ $detach == 1 ]]; then
  echo "Demo server running in the background. Stop it with: kill $PID" >&2
  exit 0
fi
trap stop EXIT INT TERM
echo "Demo server on $URL (token $TOKEN). Ctrl-C to stop." >&2
wait "$PID"

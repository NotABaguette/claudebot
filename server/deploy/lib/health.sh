# shellcheck shell=bash
# Health checks and verified downloads for install.sh (sourced; also sourced by the tests).
#
# - wait_local_health: Forge on loopback over plain HTTP (no TLS, no DNS, no certificate). This is the check
#   that decides whether an install worked: forge-updater rolls back on it, so it must not depend on anything
#   outside this machine.
# - check_public_https: the public address through Caddy. Informative only: a Let's Encrypt certificate can
#   take minutes (DNS, rate limits), and that is not a broken release. Retries with backoff, logs, returns 0.
# - fetch_verified: download an installer script to a file over HTTPS only, check it against a pinned SHA-256
#   when one is given, and log its hash when not.
# FORGE_DRY_RUN=1 makes each of them say what it would do and succeed.

health_log() { printf '%s\n' "$*" >&2; }

# The HTTP status of a URL, or 000 when nothing answered.
http_status() { # http_status <url> [timeout-s]
  curl -s -o /dev/null -w '%{http_code}' --max-time "${2:-5}" "$1" 2>/dev/null || true
}

# shellcheck disable=SC2120 # both arguments are optional
wait_local_health() { # wait_local_health [url] [timeout-s]
  local url=${1:-http://127.0.0.1:${FORGE_PORT:-8787}/health} timeout=${2:-${FORGE_HEALTH_TIMEOUT:-90}} code="" deadline
  if [ -n "${FORGE_DRY_RUN:-}" ]; then
    health_log "[dry-run] would wait up to ${timeout}s for $url to answer 200 or 401"
    return 0
  fi
  deadline=$(($(date +%s) + timeout))
  while :; do
    code=$(http_status "$url")
    case $code in
      200 | 401) # 401: up, and wants the app token
        health_log "Forge answers on $url (HTTP $code)"
        return 0
        ;;
    esac
    if [ "$(date +%s)" -ge "$deadline" ]; then
      health_log "Forge did not answer on $url within ${timeout}s (last: HTTP ${code:-000})"
      return 1
    fi
    sleep "${FORGE_HEALTH_INTERVAL:-2}"
  done
}

check_public_https() { # check_public_https <https-url>; never fails
  local url=${1%/} tries=${FORGE_TLS_TRIES:-5} delay=${FORGE_TLS_DELAY:-5} i code
  if [ "${FORGE_TLS_CHECK:-1}" = 0 ] || [ "$tries" -le 0 ]; then
    health_log "Public HTTPS check skipped (FORGE_TLS_CHECK=0)"
    return 0
  fi
  if [ -n "${FORGE_DRY_RUN:-}" ]; then
    health_log "[dry-run] would check $url/health up to $tries times (backoff from ${delay}s); never fatal"
    return 0
  fi
  for ((i = 1; i <= tries; i++)); do
    code=$(http_status "$url/health" 10)
    case $code in
      200 | 401)
        health_log "Public HTTPS OK: $url (HTTP $code)"
        return 0
        ;;
    esac
    if [ "$i" -lt "$tries" ]; then
      health_log "Public HTTPS not ready (try $i/$tries, HTTP ${code:-000}); the certificate can take a few minutes. Next try in ${delay}s"
      sleep "$delay"
      delay=$((delay * 2 > 120 ? 120 : delay * 2))
    fi
  done
  health_log "NOTE: $url does not answer over HTTPS yet. Forge itself is running (checked on 127.0.0.1)."
  health_log "      Check DNS for the name, ports 80/443 in the firewall, and: journalctl -u caddy -n 50"
  health_log "      This does not fail the install; Caddy keeps trying to get the certificate."
  return 0
}

fetch_verified() { # fetch_verified <https-url> <out-file> [sha256]
  local url=$1 out=$2 want=${3:-} got
  case $url in https://*) ;; *)
    health_log "refusing a non-HTTPS download: $url"
    return 1
    ;;
  esac
  if [ -n "${FORGE_DRY_RUN:-}" ]; then
    health_log "[dry-run] would download $url ${want:+and check sha256 $want}"
    return 0
  fi
  curl --proto '=https' --tlsv1.2 -fsSL --retry 3 --retry-delay 5 -o "$out" "$url" || return 1
  got=$(sha256sum "$out" | cut -d' ' -f1)
  if [ -n "$want" ] && [ "$got" != "$want" ]; then
    health_log "checksum mismatch for $url: got $got, pinned $want"
    rm -f "$out"
    return 1
  fi
  health_log "downloaded $url (sha256 $got ${want:+matches the pin})"
}

#!/usr/bin/env bash
# U1 acceptance on a CI runner (as root): a clean Docker daemon that cannot reach any registry, the bundle's images
# loaded from their parts, `compose up` to healthy, the team-machine probe, and a count of every connection the
# stack tried to open towards the outside.
#   sudo EGRESS_MUST_BE_ZERO=1 bash airgap-up.sh BUNDLE_DIR REPORT_DIR
#
# How "no network" is enforced:
#   - dockerd is restarted with an empty /var/lib/docker and HTTP(S)_PROXY pointing at a closed loopback port, so any
#     pull or registry lookup fails at once (and compose has pull_policy: never anyway);
#   - every service runs in the cgroup slice forge-office.slice (compose.airgap.yaml); an OUTPUT rule matching that
#     slice (host-network services: forge-server, caddy) and a DOCKER-USER rule (bridged containers, team machines
#     included) send every packet towards the runner's external interface to FO_EGRESS, which logs, counts and
#     drops it. The runner's own traffic to GitHub is not touched.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }

bundle=$(cd "${1:?bundle folder}" && pwd)
report=${2:?report folder}
here=$(cd "$(dirname "$0")" && pwd)
strict=${EGRESS_MUST_BE_ZERO:-1}
mkdir -p "$report"
compose=(docker compose --project-name forge-office --env-file /etc/forge-office/office.env
  -f "$bundle/compose.yaml" -f "$here/compose.airgap.yaml")
services=(postgres desk-api desk-worker desk-recalc forge-server caddy)
say() { printf '\n==> %s\n' "$*"; }

dump() {
  say "diagnostics"
  "${compose[@]}" ps -a || true
  for s in "${services[@]}"; do
    echo "--- $s"
    docker inspect -f '{{json .State.Health}}' "forge-office-$s-1" 2>/dev/null | head -c 2000 || true
    echo
    docker logs --tail 80 "forge-office-$s-1" 2>&1 || true
  done
}
on_exit() {
  local rc=$?
  [ "$rc" -eq 0 ] || dump
  exit "$rc"
}
trap on_exit EXIT

say "clean Docker daemon, no registry reachable"
systemctl stop docker.socket docker
rm -rf /var/lib/docker
mkdir -p /etc/systemd/system/docker.service.d
cat > /etc/systemd/system/docker.service.d/airgap.conf <<'CONF'
[Service]
Environment=HTTP_PROXY=http://127.0.0.1:9 HTTPS_PROXY=http://127.0.0.1:9 NO_PROXY=
CONF
systemctl daemon-reload
systemctl start docker
docker info --format 'docker {{.ServerVersion}}, cgroup {{.CgroupDriver}} v{{.CgroupVersion}}'
[ -z "$(docker images -q)" ] || { echo "daemon is not clean"; exit 1; }
if docker pull busybox:latest >/dev/null 2>&1; then echo "a pull succeeded: the daemon still reaches a registry"; exit 1; fi
echo "pull refused, as it should be"

say "egress counter"
ext=$(ip route show default | awk '{print $5; exit}')
iptables -N FO_EGRESS 2>/dev/null || iptables -F FO_EGRESS
iptables -A FO_EGRESS -j LOG --log-prefix "FO-EGRESS " --log-uid
iptables -A FO_EGRESS -j DROP
iptables -I DOCKER-USER 1 -o "$ext" -j FO_EGRESS
# hold the slice open so its cgroup exists before the rule that names it
systemd-run --quiet --unit=fo-slice-holder --slice=forge-office.slice sleep infinity
mode=cgroup
if ! iptables -I OUTPUT 1 -o "$ext" -m cgroup --path forge-office.slice -j FO_EGRESS 2>/dev/null; then
  mode=uid0
  echo "cgroup match unavailable: counting every root-owned connection instead (may include runner daemons)"
  iptables -I OUTPUT 1 -o "$ext" -m owner --uid-owner 0 -m conntrack --ctstate NEW -j FO_EGRESS
fi
echo "counting packets out of $ext from the stack (mode: $mode)"

say "load images from the bundle parts"
python3 - "$bundle/manifest.json" > "$report/load-order.txt" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
for img in m["images"]:
    print(img["ref"], *img["parts"])
PY
while read -r ref parts; do
  args=()
  for p in $parts; do args+=("$bundle/$p"); done
  cat "${args[@]}" | docker load
  docker image inspect "$ref" >/dev/null
done < "$report/load-order.txt"
docker images --format '{{.Repository}}:{{.Tag}}' | tee "$report/images.txt"
if grep -q / "$report/images.txt"; then echo "an image carries a registry name"; exit 1; fi

say "host layout and configuration"
bash "$here/../ci/prepare-host.sh" "$here/office.env.ci"

say "compose up"
"${compose[@]}" up -d
deadline=$((SECONDS + 480))
while :; do
  pending=()
  for s in "${services[@]}"; do
    h=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "forge-office-$s-1" 2>/dev/null || echo missing)
    [ "$h" = healthy ] || pending+=("$s=$h")
  done
  [ ${#pending[@]} -eq 0 ] && break
  if [ $SECONDS -ge $deadline ]; then echo "not healthy in time: ${pending[*]}"; exit 1; fi
  sleep 5
done
"${compose[@]}" ps
echo "all services healthy: ${services[*]}"

say "through Caddy (HTTPS, internal CA) to Forge's web app, and the desk-api stub"
code=$(curl -sk -o /dev/null -w '%{http_code}' --resolve localhost:443:127.0.0.1 https://localhost/app/)
echo "https://localhost/app/ -> $code"
[ "$code" = 200 ]
curl -sf http://127.0.0.1:8790/health | tee "$report/desk-api-health.json"
echo

say "team machine from the bundle's forge-workspace image, driven by forge-server in its container"
docker cp "$here/../ci/probe-team-machine.mjs" forge-office-forge-server-1:/tmp/probe.mjs
docker exec forge-office-forge-server-1 node /tmp/probe.mjs | tee "$report/probe.json"

say "egress attempts"
iptables -L FO_EGRESS -v -x -n | tee "$report/egress-counters.txt"
dropped=$(iptables -L FO_EGRESS -v -x -n | awk '$3 == "DROP" {print $1}')
(dmesg 2>/dev/null || journalctl -k --no-pager 2>/dev/null) | grep 'FO-EGRESS' | tail -50 > "$report/egress-log.txt" || true
cat "$report/egress-log.txt"
printf '{"egress_mode": "%s", "egress_packets_dropped": %s}\n' "$mode" "${dropped:-0}" > "$report/egress.json"
echo "packets towards the outside from the stack: ${dropped:-0}"
if [ "${dropped:-0}" -ne 0 ] && [ "$strict" = 1 ]; then
  echo "the stack tried to reach the outside (see egress-log.txt)"
  exit 1
fi
say "air-gapped install: OK"

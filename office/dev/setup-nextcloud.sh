#!/usr/bin/env bash
# Create the Desk's Nextcloud service user, its shared folder and an app password in the dev stack.
# The app password goes to ./secrets/nextcloud-app-password (mode 600) and is never printed.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p secrets && chmod 700 secrets
login_pw=$(head -c 24 /dev/urandom | base64 | tr -d '/+=')
docker compose exec -T -u www-data -e OC_PASS="$login_pw" nextcloud php occ user:add --password-from-env --display-name "Forge Desk" forgedesk >/dev/null 2>&1 \
  || docker compose exec -T -u www-data -e OC_PASS="$login_pw" nextcloud php occ user:resetpassword --password-from-env forgedesk >/dev/null
out=$(docker compose exec -T -u www-data -e NC_PASS="$login_pw" nextcloud php occ user:auth-tokens:add --password-from-env forgedesk)
app=$(printf '%s\n' "$out" | grep -oE '[A-Za-z0-9]{5}(-[A-Za-z0-9]{5}){4}|[A-Za-z0-9]{40,}' | head -1)
[ -n "$app" ] || { echo "could not create an app password" >&2; exit 1; }
(umask 077 && printf '%s' "$app" > secrets/nextcloud-app-password)
curl -fsS -u "forgedesk:$app" -X MKCOL "http://127.0.0.1:8081/remote.php/dav/files/forgedesk/AI%20Workspace" -o /dev/null || true
echo "forgedesk ready; app password in $(pwd)/secrets/nextcloud-app-password; shared folder /AI Workspace"
echo "Live tests: NEXTCLOUD_TEST_URL=http://127.0.0.1:8081 NEXTCLOUD_TEST_USER=forgedesk NEXTCLOUD_TEST_PASSWORD_FILE=$(pwd)/secrets/nextcloud-app-password"

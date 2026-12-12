# Forge Office {{VERSION}}: runbook

Built from commit `{{COMMIT}}`. Target: Ubuntu 24.04, amd64, no internet.

## 1. Check the bundle before anything else

```
python3 bin/verify_bundle.py . --allowed-signers /etc/forge-office/allowed_signers --require-release
```

`/etc/forge-office/allowed_signers` is the release key pinned at first install. Never use a key file that came in
this folder. A bundle whose manifest says `unsigned-test` is a test build: do not install it on the department's
server.

## 2. Install or update

Use `bin/forge-office-update install .` or `bin/forge-office-update update .` (from the Windows PC:
`ForgeOffice.ps1 install` / `update`). It verifies, backs up, loads the images, migrates, starts and checks, and
rolls back on failure.

If `bin/README.txt` says the updater is not built yet, use the manual start below.

## 3. Manual start (no updater)

As root, from this folder:

```
# Docker, first install only
apt-get install -y ./docker/*.deb            # if Docker is not installed yet

# host folders and owners (see office/deploy/README.md, "Host layout")
install -d -m 755 /srv/forge /srv/forge/config /srv/forge-office /srv/forge-office/logs /etc/forge-office/tls
install -d -m 700 -o 999 -g 999 /srv/forge-office/pg
install -d -m 750 -o 10010 -g 10010 /srv/forge-office/library /srv/forge-office/evidence /srv/forge-office/logs/desk
install -d -m 700 -o 10020 -g 10020 /srv/forge-office/caddy
# /etc/forge-office/office.env, mode 600: FORGE_OFFICE_SITE, FORGE_PUBLIC_URL, APP_TOKEN, POSTGRES_PASSWORD, ...

# images: each tar is the concatenation of its parts, in manifest order
for img in forge-office-postgres forge-office-caddy forge-server forge-office-desk forge-workspace; do
  cat images/$img.tar.part* | docker load
done

docker compose --project-name forge-office --env-file /etc/forge-office/office.env -f compose.yaml up -d
docker compose --project-name forge-office -f compose.yaml ps        # every service "healthy"
```

Then open `https://<FORGE_OFFICE_SITE>/app/`. With `FORGE_OFFICE_TLS=internal`, install Caddy's root certificate
(`/srv/forge-office/caddy/caddy/pki/authorities/local/root.crt`) on the department's PCs.

## 4. Roll back by hand

Start the previous release's `compose.yaml` (its images are still loaded, tagged with its version). The desk
database is not rolled back by this; the updater restores it from the backup it took before the update.

## 5. What this release contains

See `CHANGELOG.md` and `manifest.json` (`components`, `migrations`, `images`).

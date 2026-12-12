# Forge Office: install and update guide

One package for the air-gapped Ubuntu 24.04 (x86-64) server. It contains:

- **Nextcloud**, the file library, with its own PostgreSQL and Redis: `https://<server>/`
- **ONLYOFFICE Docs** inside Nextcloud: .xlsx/.docx/.pptx open in the browser with live co-editing (`/ds/`)
- **Forge**, the AI: `https://<server>:8443/`. Forge has no base-path setting, so it has its own port. Cookies
  are not port-scoped, so the Nextcloud session cookie also reaches Forge.
- **AI Workspace**: one folder, `/srv/forge-office/shared`. Every Nextcloud user sees it as "AI Workspace", and
  Forge sees it at the same path. A file written on either side shows up on the other side straight away.
- **Caddy** for HTTPS, using its own certificate authority (no internet needed)
- the Docker Engine packages, so the server needs nothing from the internet

The Desk image (`office/desk`) is **not** included. It has never been built or tested in CI, and its API does
not exist yet.

You need:

- a Windows PC with internet access
- SSH access to the server with a key, as a user that can `sudo`
- the address of your LLM gateway (URL and API key), if you want to enter it during the install

## First install

### Option A: from the Windows PC (recommended)

Open PowerShell in `office\deploy\windows` (from this repository, or from the bundle's `windows\` folder) and run:

```powershell
.\Install-ForgeOffice.ps1 -Server 192.168.1.20 -User admin -KeyFile $HOME\.ssh\id_ed25519
```

The script does the following:

1. Asks for, in order:
   - the server's **sudo password** (hidden)
   - the **address** people will type in the browser (the server's LAN IP or DNS name)
   - the **LLM gateway URL** and **API key** (hidden). Either can be left blank and set later under Forge >
     Settings.
2. Downloads the newest bundle from this repository's GitHub Actions. It asks for a GitHub token, unless
   `gh` is installed and signed in. To use a bundle you already have, pass `-Bundle D:\forge-office-x.y.z`
   (a folder or the downloaded `.zip`).
3. Copies the bundle with `scp` and runs the installer on the server. The sudo password and the answers travel
   only over the SSH connection's input. They are never placed on a command line or in a file on either machine.
4. Prints the addresses, the **Nextcloud admin password** and the **Forge app token**. Store them in your
   password manager.

On the first connection, SSH saves the server's host key. Check the fingerprint it shows once against the
server's `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.

### Option B: USB stick

1. Copy the bundle folder `forge-office-x.y.z` to the server. To get it, unzip the `forge-office-bundle`
   artifact from the newest "Office bundle" run in GitHub Actions.
2. On the server, run:

   ```bash
   sudo bash forge-office-x.y.z/forge-office.sh install forge-office-x.y.z
   ```

   It asks the same questions. The first start of Nextcloud and ONLYOFFICE takes a few minutes.

### After the install

1. **Trust the certificate** on each PC. Copy `/srv/forge-office/caddy/caddy/pki/authorities/local/root.crt`
   from the server, double-click it, then choose Install Certificate > Local Machine > "Trusted Root
   Certification Authorities". Do not delete `/srv/forge-office/caddy`: it holds that authority.
2. Open `https://<server>/` and sign in to Nextcloud as `admin`. Then create the users under Accounts.
3. Open `https://<server>:8443/` and paste the Forge app token. If you left the LLM gateway blank, set it under
   Settings > Model provider.

Where the secrets are kept on the server (root only, mode 600; never in the repository):

- `/etc/forge-office/office.env`: the host name and the generated Nextcloud and ONLYOFFICE secrets
- `/srv/forge/config/forge.env`: the Forge app token and the model provider

## Updating

From the Windows PC:

```powershell
.\Update-ForgeOffice.ps1 -Server 192.168.1.20 -User admin -KeyFile $HOME\.ssh\id_ed25519
```

From a USB stick:

```bash
sudo forge-office update forge-office-x.y.z
```

An update runs these steps in order:

1. Checks the SHA-256 of every file in the bundle. It refuses the bundle if any byte differs or if a file is
   not listed.
2. Takes a backup. This means:
   - a Nextcloud database dump
   - then, with the stack stopped, a copy of every data folder into `/srv/forge-office/backups/` (the newest 3
     are kept)
3. Loads the new images and starts them.
4. Waits until every service is healthy and Nextcloud, ONLYOFFICE and Forge answer through HTTPS.
5. If anything fails, it **rolls back automatically**: it restores the backup and starts the previous version.

Other commands on the server:

```bash
sudo forge-office status      # version, health of each service, backups, disk
sudo forge-office backup      # backup now (the services stop for the copy)
sudo forge-office rollback    # back to the newest backup and the version it was taken on
```

## Release signatures (optional)

Every bundle carries `SHA256SUMS`, signed with a throwaway key. Its `SIGNING` file says `unsigned-test`.
Bundles built from a `v*` tag also get a release signature, attached to that tag's GitHub release
(`SHA256SUMS.sig`, `SIGNING`, `allowed_signers`). `Update-ForgeOffice.ps1` fetches it automatically.

To make the server require the release signature:

1. Copy `allowed_signers` from the release to `/etc/forge-office/allowed_signers`.
2. From then on, `install` and `update` refuse any bundle that is not release-signed.

Repository setup, done once by the owner:

1. Create the GitHub environment **`release`** under Settings > Environments, with a **required reviewer**.
2. Add the secret `FORGE_OFFICE_SIGNING_KEY` to it. This is an ssh ed25519 private key, made with
   `ssh-keygen -t ed25519 -f forge-office-release`.

Only the tag-only `release-sign` job can read the secret. That job runs no third-party actions.

## How it fits together (for maintainers)

- `compose.yaml` runs six services:
  - `caddy` and `forge-server` on the host network. Forge binds its internal listener to the gateway of the
    `forge` Docker network it creates for team machines.
  - `nextcloud`, `nextcloud-db` and `redis`. The databases sit on an internal network with no route out.
  - `onlyoffice`, with JWT enabled.
- Every image is a local tag, `forge-office-<name>:<version>`, loaded from the bundle and never pulled. The
  upstream images are pinned by digest in `bundle/Build-Bundle.ps1`.
- forge-server mounts the Docker socket and `/srv/forge` at the same path, so the bind mounts it asks Docker
  for, for team machines, resolve on the host. It runs as uid 0 by design.
- The ONLYOFFICE plugin folder `/srv/forge-office/onlyoffice-plugins` is mounted over ONLYOFFICE's
  `sdkjs-plugins`:
  - It is refreshed from the image on every install and update.
  - When `office/onlyoffice-plugin/forge-ai/config.json` exists at build time, the bundle carries that plugin.
    It is copied in under its GUID and added to ONLYOFFICE's plugin autostart list.
- The ONLYOFFICE connector app for Nextcloud is fetched at build time from the Nextcloud app store, in the
  release that matches the bundled Nextcloud. It is installed offline with `occ`.
- Team machines (the per-chat containers) do not mount the shared folder. Forge's own process does, at
  `/srv/forge-office/shared`.
- CI (`.github/workflows/office-bundle.yml`) runs these checks:
  - builds the bundle
  - installs it on a clean Docker
  - checks Nextcloud, ONLYOFFICE and AI Workspace in both directions
  - has forge-server drive a team machine
  - confirms that a tampered bundle is refused
  - confirms that a broken update rolls back
  - runs update, backup and rollback
  - uploads the bundle as the `forge-office-bundle` artifact

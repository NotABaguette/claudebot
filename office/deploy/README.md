# Forge Office: install and update guide

One package for the air-gapped Ubuntu 24.04 (x86-64) server. It contains:

- **Nextcloud**, the file library, with its own PostgreSQL and Redis: `https://<server>/`
- **ONLYOFFICE Docs** inside Nextcloud: .xlsx/.docx/.pptx open in the browser with live co-editing (`/ds/`)
- **Forge**, the AI: `https://<server>:8443/`. Forge's web app uses absolute paths (`/app`, `/runs`, `/auth`,
  and so on), so it gets its own origin. Nextcloud's top bar has an **AI Tasks** entry that opens
  `https://<server>:8443/app/tasks` (the External sites app, installed offline).
- **Forge AI panel** in ONLYOFFICE spreadsheets. It talks to Forge's live-sheet bridge at
  `https://<server>/livesheet/` on the same origin as Nextcloud, so the user's Nextcloud session signs it in. That
  path is the only Forge path served on the main host.
- **AI Workspace**: one folder, `/srv/forge-office/shared`. Every Nextcloud user sees it as "AI Workspace", and
  Forge sees it at the same path (`FORGE_OFFICE_SHARED_DIR`). Delegated tasks work in one subfolder per team. A
  file written on either side shows up on the other side straight away.
- **Caddy** for HTTPS, using its own certificate authority (no internet needed)
- the Docker Engine packages, so the server needs nothing from the internet

- **Office tools for the AI** (the Desk, `office/desk`): every team can read and edit the files in "AI Workspace"
  through a Nextcloud service user (`forgedesk`) the installer creates, with an app password it keeps in
  `/etc/forge-office/office.env`. **Memory** and the **file index** (every 15 minutes, keyword search, no embedding
  model needed) are on.
- **Live co-editing between people and the AI**: ONLYOFFICE reaches Forge only through the co-editing relay
  (`coedit-relay`, a fixed address on ONLYOFFICE's private network that forwards the file and save-callback routes and
  nothing else). The JWT secret is generated at install and set in ONLYOFFICE, the Nextcloud connector and Forge's
  vault. Nothing to type in any Settings screen.

You need:

- a Mac (or a Windows PC) with internet access and Docker Desktop
- the Ubuntu 24.04 server reachable over SSH as a user that can `sudo`

## Install in three steps (Mac)

1. **Build** the bundle on the Mac, in this repository (Docker Desktop running; on Apple Silicon the images are
   built for the server's linux/amd64 automatically):

   ```sh
   bash office/deploy/bundle/build-bundle.sh
   ```

   It prints the folder it made: `dist/office-bundle/forge-office-<version>/` (images, Docker packages, Nextcloud
   apps, scripts and checksums: everything the server needs; it needs no internet).
2. **Copy** it to the server:

   ```sh
   scp -r dist/office-bundle/forge-office-<version> admin@192.168.1.20:
   ```
3. **Install** with one command on the server:

   ```sh
   ssh -t admin@192.168.1.20 sudo bash forge-office-<version>/forge-office.sh install --accept-test-bundle
   ```

   It asks for the server's address (Enter takes the detected LAN address) and, optionally, your LLM gateway URL
   and key. It then installs Docker if needed, starts everything, wires co-editing, the Office tools, memory and
   the file index, and ends with one summary: the addresses, the files that hold the admin password and Forge's
   app token (never the secrets themselves), and a health line per service, including the ONLYOFFICE editor and
   the ONLYOFFICE → Forge callback, checked on the server itself (no certificate needed). Running it again is
   safe: secrets are kept, nothing is rotated.

   `--accept-test-bundle` is needed until the release key exists (see "Release signatures"): a bundle you build
   yourself carries a test signature only; every file is still checked against SHA256SUMS.

To remove it: `sudo forge-office uninstall` (asks first; keeps data and secrets), or
`sudo forge-office uninstall --purge` to delete all data, settings and backups too. Add `--yes` to skip the
question. Docker itself stays installed.

The Windows route below does the same from PowerShell (`Build-Bundle.ps1` makes the same bundle with the same
pinned images).

You also need, for the Windows route:

- a Windows PC with internet access
- SSH access to the server with a key, as a user that can `sudo`
- the address of your LLM gateway (URL and API key), if you want to enter it during the install

## First install

### Option A: from the Windows PC (recommended)

Open PowerShell in `office\deploy\windows` (from this repository, or from the bundle's `windows\` folder) and run:

```powershell
.\Install-ForgeOffice.ps1 -Server 192.168.1.20 -User admin -KeyFile $HOME\.ssh\id_ed25519
```

Until the release key is set up (see "Release signatures"), add `-AcceptUnsignedTestBundle`. Without it the
script refuses bundles that are not release-signed.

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

### Building the bundle on your Windows PC

Downloading the CI artifact can be slow. You can build the same bundle locally instead. You need Docker Desktop
(running, Linux containers), Git for Windows, about 40 GB of free disk, and internet access.

```powershell
git clone https://github.com/NotABaguette/claudebot.git
cd claudebot\office\deploy\windows
git checkout claude/lucid-davinci-oc9mhf
.\Build-ForgeOfficeBundle.ps1          # add -Pull later to rebuild from the newest code
```

It prints the bundle folder and the exact `Install-ForgeOffice.ps1 ... -Bundle <folder> -AcceptUnsignedTestBundle`
command. Locally built bundles are test builds, so they always need `-AcceptUnsignedTestBundle`.

### Option B: USB stick

1. Copy the bundle folder `forge-office-x.y.z` to the server. To get it, unzip the `forge-office-bundle`
   artifact from the newest "Office bundle" run in GitHub Actions.
2. On the server, run:

   ```bash
   sudo bash forge-office-x.y.z/forge-office.sh install forge-office-x.y.z
   ```

   For a bundle that is not release-signed (any build until the release key exists), add
   `--accept-test-bundle` before the folder name.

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

Updates always run through the installed tool, `/usr/local/sbin/forge-office`, and never through the copy of
the script inside the new bundle. The new bundle's script is installed only after the bundle has passed
verification.

Updates **fail closed**:

- A bundle without a valid release signature is refused.
- A CI test build (`unsigned-test`) can only be installed with an explicit `--accept-test-bundle`. In the Windows
  scripts this is `-AcceptUnsignedTestBundle`. Until the release key exists, every bundle is a test build, so
  you need that switch for both install and update.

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

## Release signatures

Every bundle carries `SHA256SUMS`, signed with a throwaway key. Its `SIGNING` file says `unsigned-test`.
Bundles built from a `v*` tag also get a release signature, attached to that tag's GitHub release
(`SHA256SUMS.sig`, `SIGNING`, `allowed_signers`).

The Windows scripts only accept bundles they can trace back to this repository:

- The artifact must come from the `office-bundle` workflow, from a `push` in this repository (not a fork), to
  the main branch or a `v*` tag. The name of the artifact alone is not enough.
- If a `v*` release exists, its bundle is preferred.
- Before anything is copied, the script checks every file on the PC: the SHA-256 against `SHA256SUMS`, no
  unlisted files, and the release signature (with `ssh-keygen`, which comes with Windows OpenSSH).

Setting up the release key, done once by the owner:

1. Make the key pair:

   ```bash
   ssh-keygen -t ed25519 -C forge-office-release -f forge-office-release
   ```

2. Paste the one-line public key (`forge-office-release.pub`, starting `ssh-ed25519 AAAA...`) into **both**
   constants, then commit. A test checks that the two match.
   - `RELEASE_PUBKEY='...'` in `office/deploy/server/forge-office.sh`
   - `$script:ReleasePublicKey = '...'` in `office/deploy/windows/ForgeOffice.Common.ps1`
3. In GitHub, create the environment **`release`** under Settings > Environments, with a **required reviewer**.
4. Add the private key to that environment as the secret `FORGE_OFFICE_SIGNING_KEY`.
5. Tag a release, for example `v0.2.0`.

What happens after that:

- Only the tag-only `release-sign` job can read the secret. That job runs no third-party actions.
- `install` pins the public key on the server, in `/etc/forge-office/allowed_signers`.
- Every later `update` requires a valid signature by that key.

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
- **Delegated tasks.** Forge mounts each team's subfolder of the shared folder into that team's machine for the
  task. `FORGE_OFFICE_SHARED_DIR` is set, and the folder sits at the same host path.
- **Live-sheet bridge.** Forge checks each caller's Nextcloud session at `NEXTCLOUD_INTERNAL_URL`, which is
  `http://127.0.0.1:8080`, Nextcloud's loopback port. `127.0.0.1` is a trusted domain for this.
  - The bundle writes the plugin's `settings.js` with `window.FORGE_BASE = ""`, so the panel connects to
    `wss://<server>/livesheet/ws`.
  - The panel's code was changed so that an empty value no longer falls back to `/forge`.
- **ONLYOFFICE isolation.**
  - Network: ONLYOFFICE sits on its own small network, `ds` (`172.31.252.0/28`). The only other member is
    Nextcloud, at a fixed address, `172.31.252.2`.
  - Private and metadata addresses stay refused (`ALLOW_PRIVATE_IP_ADDRESS=false`). The request filter in
    `/srv/forge-office/onlyoffice/local-production-linux.json` allow-lists only Nextcloud's address. That file
    is written by `forge-office.sh` and mounted read-only.
  - Incoming: `ipfilter` admits only loopback, that network's gateway (Caddy, through Docker's proxy) and
    Nextcloud.
  - ONLYOFFICE's filter takes addresses, not service names, so the subnet is fixed. If it clashes with your
    LAN, change it in `compose.yaml` and in `DS_*` in `forge-office.sh`.
  - Residual risk: ONLYOFFICE can still reach every port of the Nextcloud container. Nextcloud only listens on
    80 there.
- CI (`.github/workflows/office-bundle.yml`) runs these checks:
  - builds the bundle
  - installs it on a clean Docker
  - checks Nextcloud, ONLYOFFICE and AI Workspace in both directions
  - has forge-server drive a team machine
  - confirms that a tampered bundle is refused
  - confirms that a broken update rolls back
  - runs update, backup and rollback
  - uploads the bundle as the `forge-office-bundle` artifact

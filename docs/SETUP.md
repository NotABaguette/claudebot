# Setting up Forge

Forge has two parts:

- **The server** runs on your machine. It holds your Anthropic API key, streams chat replies, runs each team's Linux machine, runs background work and routines, and stores what the team learns. It runs on a Linux VPS or on a Mac at home.
- **The apps** are clients of the server's chat engine, and all show the same chats: a native iPhone app (build it with Xcode, or sideload the IPA that CI builds), a web app the server serves to any browser (it can also go on the iPhone's home screen), and Telegram.

The only thing that leaves your server is the calls to Claude. Your API key never leaves the server: the phone holds only a pairing token, and the team machines get a short-lived run token instead.

**Time:** about 20 minutes.

**You need:**

- a model API key: Anthropic's from [console.anthropic.com](https://console.anthropic.com), or any Anthropic- or OpenAI-compatible provider's (see [Model provider](#model-provider-and-claude-subscription))
- a Linux VPS with Ubuntu 22.04 or 24.04 or Debian 12. 2 vCPU and 4 GB RAM is plenty for a few teams; each team machine is capped at 4 GB and 2 CPUs by default. A Mac works too (see [Running on a Mac](#running-on-a-mac)).
- HTTPS in front of the server, either:
  - a domain pointed at the VPS (Caddy gets the certificate), or
  - [Tailscale](https://tailscale.com), which gives you a private `https://<machine>.<tailnet>.ts.net` address with nothing exposed to the internet
- a Mac with Xcode 16 or later, to build the app
- an Apple Developer account, only if you want push notifications

> **Billing.** The app's chat, the Loop Master and the Coach use your model provider's API, billed per token. Claude Code on the team machines (background runs, loop workers, routines) can use your Claude Pro or Max subscription instead, with a token from `claude setup-token`: see [Claude subscription](#claude-subscription-for-the-team-machines). Background runs stop at a dollar budget: $2 by default, set with `RUN_BUDGET_USD`, and changeable per run in the app.

---

## 1. Install the server (VPS)

```bash
git clone <this repo> forge && cd forge

# With a domain (point an A/AAAA record at the VPS first; ports 80 and 443 open):
sudo FORGE_DOMAIN=forge.example.com bash server/deploy/install.sh

# Or with Tailscale (run `tailscale up` first), with nothing exposed publicly:
sudo bash server/deploy/install.sh
```

The script does the following, and re-running it upgrades in place:

1. installs Docker and Node.js 22
2. copies the server to `/opt/forge/server` and builds it
3. builds the team machine image `forge-workspace` (Ubuntu 24.04 with git, Node, Python, build tools, tmux and ripgrep)
4. asks for your API key (or skip it and add it later in the app under **Settings → Model provider**) and writes `/etc/forge/forge.env`, readable by root only
5. starts the `forge` systemd service on `127.0.0.1:8787`
6. sets up HTTPS (Caddy, or `tailscale serve`)
7. prints a pairing link

Keep the `forge://pair?...` link private: anyone with it can use your server and spend on your API key. To print it again, or to rotate the token:

```bash
sudo node /opt/forge/server/scripts/pair.mjs https://forge.example.com            # print
sudo node /opt/forge/server/scripts/pair.mjs https://forge.example.com --rotate   # new token, old links stop working
```

Check that the server is up:

```bash
curl -H "Authorization: Bearer <APP_TOKEN>" https://forge.example.com/health
# {"ok":true,"apiKey":true,"push":false,"selfHosted":true,"machine":{"runtime":"docker","ok":true,"docker":"27.x","teams":0,"running":0}}
```

**Day to day:**

| | |
|---|---|
| Logs | `journalctl -u forge -f` |
| Config | `/etc/forge/forge.env`, then `systemctl restart forge` |
| Data | `/srv/forge`: `forge.db` (SQLite), `brain/` (memories and skills), `teams/` (each team's `/workspace`). Back up this folder. |
| Team machines | `docker ps --filter label=forge.chat` |
| Upgrade | `git pull && sudo bash server/deploy/install.sh` |

**Optional: project repositories.** In the app, open the chat menu and choose **Project repo** with an `https://` git URL. The team machine clones it into `/workspace/repo`. Bots work on `forge/<task>` branches, never the default branch, and `git push` waits for your approval. For private GitHub repos, add `GITHUB_TOKEN=` (a fine-grained token with *Contents: read and write* on that repo) to `forge.env`. For other hosts, set up git credentials inside the team machine from the app's terminal.

### Or: a Hetzner Cloud server in one command

From any computer with Node 22 and a checkout of this repo, with a Hetzner Cloud API token (**Security → API tokens**, read & write):

```bash
HCLOUD_TOKEN=... node server/scripts/hetzner.mjs --type cx33 --location nbg1
```

The script:

- creates a `forge` firewall (HTTP and HTTPS only; SSH is closed)
- creates the server with a first-boot script (`server/deploy/cloud-init.sh`) that clones this repo and runs `install.sh`
- prints the address (`https://<ip>.sslip.io`, so no domain is needed), the pairing link and the updater token

The install finishes about 5–10 minutes after the server boots; its log is `/var/log/forge-install.log`. If it fails twice, `http://<ip>/` shows which step failed and the end of the log, with secrets redacted.

- **API key:** add it in the app under **Settings → Model provider**. To install with it instead, pass `ANTHROPIC_API_KEY=` to the script.
- **Your own domain:** use `--domain forge.example.com` and point its A record at the IP.
- **Emergencies:** with SSH closed, use the server's **Console** in the Hetzner web UI. Hetzner emails you the root password.

Team machines are blocked from the cloud metadata service (`forge-firewall.service`), which holds the install script.

### Updating the server

`install.sh` also sets up **forge-updater**, a small root service that updates Forge on request, so you never need SSH. It listens only on 127.0.0.1, and Caddy forwards `https://<server>/_update/` to it. With Tailscale, it's `tailscale serve --set-path /_update`.

```bash
FORGE_UPDATE_TOKEN=... node server/scripts/update.mjs https://<server>                    # latest commit of the branch
FORGE_UPDATE_TOKEN=... node server/scripts/update.mjs https://<server> update --branch main
FORGE_UPDATE_TOKEN=... node server/scripts/update.mjs https://<server> status             # commit, branch, last jobs
FORGE_UPDATE_TOKEN=... node server/scripts/update.mjs https://<server> rollback           # the commit before the last update
FORGE_UPDATE_TOKEN=... node server/scripts/update.mjs https://<server> restart
```

An **update**:

1. fetches the branch from the repo that was cloned at install
2. checks it out in `/opt/forge/src`
3. re-runs `install.sh`, which keeps your data, tokens, key and domain
4. waits until the server answers again

If the install or that check fails, it reinstalls the commit that was running before. The log streams to your terminal while it works.

**Things to know:**

- **Its own token.** It uses `UPDATE_TOKEN` in `/etc/forge/updater.env`, not the app's token, so the phone can't trigger root actions. `hetzner.mjs` prints it; a manual install prints it once at the end.
- **Fixed commands.** It accepts only the commands above and never runs a command it's sent. Branch names are checked, and the repo URL can only be changed in its config file.
- **Lockout.** After 5 bad tokens, the caller is locked out for 10 minutes.
- **Whoever can push to that branch can run code as root** on your server through an update, just as with any install from git. Keep the branch protected.
- **Runs in progress are interrupted** when the server restarts. Loops can be resumed afterwards.
- **Picking a quiet moment.** `GET /status/busy` (app token) answers `{"busyChats": 0, "activeRuns": 0}` when nothing is working. It returns counts only, never chat titles or text.

## 2. Push notifications (optional)

Skip this step if you don't have an Apple Developer account. Without it, results and approvals show up when you open the app.

1. At [developer.apple.com](https://developer.apple.com), go to **Certificates, IDs & Profiles → Keys**. Create a key with **Apple Push Notifications service** and download the `.p8` file.
2. Add the key and its details to `/etc/forge/forge.env`, then run `systemctl restart forge`:

   ```bash
   APNS_KEY_P8="-----BEGIN PRIVATE KEY-----\nMIGT...\n-----END PRIVATE KEY-----"   # the .p8 contents, with newlines as \n
   APNS_KEY_ID=ABC123DEFG
   APNS_TEAM_ID=TEAM123456
   APNS_BUNDLE_ID=com.yourname.forge.app    # must match the app's bundle ID (step 3)
   APNS_SANDBOX=true                         # true for builds run from Xcode; false for TestFlight or the App Store
   ```

## 3. Build the app

```bash
brew install xcodegen
cd ios
xcodegen generate       # creates Forge.xcodeproj from project.yml (pulls SwiftTerm for the terminal)
open Forge.xcodeproj
```

1. In `project.yml`, set `bundleIdPrefix` and `PRODUCT_BUNDLE_IDENTIFIER` to your own reverse-DNS names (for example `com.yourname.forge.app`). Run `xcodegen generate` again afterwards.
2. In Xcode, under **Signing & Capabilities**, pick your team. If you have no paid account, remove the Push Notifications capability; everything else still works.
3. Run the app on your iPhone. Sign in with your server's address and app token (`APP_TOKEN` in `/etc/forge/forge.env`), or tap **Paste a pairing link**, or open the pairing link from Notes or Messages. With Tailscale, the phone must be on your tailnet too: install the Tailscale app.

### Without a Mac: the IPA from CI

Every push builds an unsigned `Forge.ipa` (the `ios-ipa` job in GitHub Actions; download the **Forge-ipa** artifact from the run).

1. Sign and install it with [Sideloadly](https://sideloadly.io) or [AltStore](https://altstore.io) and your Apple ID.
2. With a free Apple ID the app must be re-signed every 7 days (AltStore does it in the background), and push notifications don't work: results still show up when you open the app.
3. With a paid Apple Developer account, set your bundle ID and team in `project.yml` and build it yourself for push (step 2 above).
4. Sign in as in step 3.

### What the iPhone app does

The same as the web app, screen for screen, on the server's chat engine: chats and teams with replies that stream in step by step, approvals, questions you answer with a tap, edit and resend, answer again, ratings and edit to teach, attachments, open work, YOLO mode; the team architect (Build tab); background runs and loops, the approvals inbox and Activity; goals and automations; memory, the library and the team machine (terminal, files, previews); bots, learning and skills; settings, connections, Telegram and the audit log. On top of that it has voice mode (**⋯ → Voice mode**: talk, and hear each bot answer in its own voice), dictation in the message box, and push notifications.

## 4. Try it

1. Open **Build**, describe what you need (for example "a landing page for my app, shipped this week"), answer the architect's questions and tap **Create**. You get a team laid out for the work, with a Lead.
2. Send "Plan it." The Lead plans and hands work to teammates; each handoff shows up as a line in the chat. Pages the bots save are in **⋯ → Library**.
3. Ask `@Engineer scaffold it and start the dev server`.
   - The commands run on the team machine. Each one is a step in the reply: tap it to see the output.
   - Anything risky shows **Allow / Deny**.
   - **⋯ → Machine** has a terminal, the files and a preview of the dev server.
4. Under a reply, tap ✎ (**Edit to teach**) and rewrite it the way you wanted. The Coach turns the difference into a preference that bot keeps.
5. Ask for something long, for example "research our three main competitors and write a report". The bot starts a background run and the chat stays free. Lock your phone: you get a push when it ends or needs approval, and its report lands in the chat.
6. **⋯ → Goals** and **⋯ → Automations** keep the team working while you're away: a goal with a metric, schedules, a heartbeat and webhook triggers.

---

## The team machine

Each team (each chat) gets one Docker container, `forge-team-<id>`, shared by all its bots, both in chat and in background runs.

| Inside the machine | |
|---|---|
| `/workspace` | the team's folder, stored on the server at `/srv/forge/teams/<id>`. It survives restarts and upgrades. Logs of commands are in `/workspace/.forge/logs`. |
| `/workspace/repo` | the project repo, if you set one |
| `/mnt/memory/<store>` | the memory stores (`you`, `team-<id>`, `bot-<id>`) and `skills`, which is read-only |
| `/opt/forge/bin` | the agent program for background runs, read-only. The server keeps it at `/srv/forge/agent-bin`, so machines still have it after an update; a machine that has lost it is recreated the next time it is used. |
| network | the internet, plus the server's model proxy. No Docker socket, no host files, no API key (a Claude subscription token, if you set one, is in Claude Code's environment). |

**Approvals.** Each bot has a **Team machine** setting in the bot editor:

| Setting | What happens |
|---|---|
| Ask for risky commands (default) | Most commands run straight away. These wait for your **Allow**: `sudo`, system package installs, global installs, `pip install`, `curl … \| sh`, `rm -r` (except temporary and rebuildable folders such as `node_modules`), `git push`, `git reset --hard`, `git clean`, disk tools, recursive `chmod`/`chown`, `docker`/`kubectl`, `ssh`/`scp`, `shutdown`/`reboot`, and writes outside `/workspace`, `/tmp` and `/mnt/memory`. |
| Run freely | Nothing waits. |
| Ask before every command | Every command and file change waits. |
| No machine access | The bot only talks. |

- Approvals show up inline in the chat, in **Waiting for you** on the chat list, and as a push notification.
- An approval nobody answers expires after 10 minutes and counts as **Deny**. The bot is told and finds another way.
- The approval rules are a guardrail against mistakes, not a security boundary. **The container is the boundary.** A bot can do anything a root user inside that container can, and nothing outside it.

**Restarting.** **⋯ → Restart machine** removes the container and starts a fresh one. `/workspace` and memories are kept, but anything installed outside `/workspace` (for example with `apt`) is gone. The container is also recreated when the team's members change, because its memory mounts change.

**Limits.** Set `FORGE_TEAM_MEMORY` (default `4g`) and `FORGE_TEAM_CPUS` (default `2`) in `forge.env`. Commands time out after 2 minutes unless the bot asks for longer (up to an hour), and servers run in the background.

## Security model

- **The app ↔ the server.** Every request needs the app token, over HTTPS. Preview links are signed and expire after 12 hours.
- **The web app.**
  - Its sign-in cookie can't be read by page scripts (`HttpOnly`). It is sent only to your server's own address (`__Host-`, `SameSite=Strict`), and the server stores only a hash of it.
  - Requests that change something must also come from the app's own page.
  - Sign-in is limited to 10 wrong tokens per 15 minutes per address.
  - Bot replies are shown as text: raw HTML never runs, images aren't loaded, and links open in a new tab.
  - The page's Content-Security-Policy allows only the app's own scripts.
- **The API key** lives only in `/etc/forge/forge.env` (`MODEL_API_KEY`).
  - A provider URL set from the app must be public https. The server resolves it and refuses private, loopback and link-local addresses, so the app can't point it at the updater or cloud metadata. A key is never sent to a new host: changing the address needs the key again.
  - Chat replies are proxied by the server.
  - Background runs get a run token that only works for model calls, only through the server's internal proxy (`FORGE_INTERNAL_PORT`, default 8788, bound to the Docker network gateway), and only until the run ends.
- **Bots can't change their own permissions.** Background runs ignore any Claude Code settings files in the workspace, so a bot can't grant itself tools.
- **The server runs as root**, because it manages Docker, which is root-equivalent. Run it on a machine you'd trust with that, and don't add other services to the `forge` Docker network.

## Web search

Bots search the web and read pages through services that run on your own server, not through the model provider's paid search.

- **What runs.** `install.sh` starts two containers (Docker Compose project `forge-web`, `server/deploy/websearch/compose.yaml`):
  - **SearXNG** searches several engines at once and needs no API keys. It listens on `127.0.0.1:8890`, with a 512 MB memory cap.
  - **Crawl4AI** opens pages in a headless browser and returns clean markdown, so JavaScript-heavy sites work too. It listens on `127.0.0.1:11235`, with a 3 GB memory cap, and needs a token that only the server holds.
  - Their keys are in `/etc/forge/websearch.env`, and SearXNG's settings are in `/etc/forge/searxng/settings.yml`.
- **The tools.** A bot with **Search the web** on gets three tools, in chat and in background runs alike:
  - `web_search` returns up to 10 results.
  - `read_page` returns one page as markdown (the first 40,000 characters).
  - `crawl_site` reads up to 20 pages of one site.

  Claude Code's own WebSearch and WebFetch are turned off on the team machines. Because the requests leave from the server, this works with any model provider and from a team machine whose internet is closed.
- **Safety.**
  - Only public `http(s)` addresses can be read. Local, private and cloud-metadata addresses are refused, and so are URLs with a password. Each redirect is checked again, and the address is checked again when the connection is made.
  - The crawler's network (`172.29.71.0/24`) is firewalled away from private ranges and from the server itself (`forge-firewall.service`), so a page's own scripts and redirects can't reach them either.
  - Page text is marked as untrusted data for the bot.
- **Check it.** **Settings → Model** shows whether search and the page reader are up, and warns if the crawler firewall is missing. You can also check from the server:

  ```
  docker compose -p forge-web ps
  curl -s 'http://127.0.0.1:8890/search?q=test&format=json' | head -c 300
  ```

  If the page reader is down, `read_page` falls back to a plain download (no JavaScript). An update (`update.mjs`) pulls and restarts both services.
- **Firecrawl later.** If you need Firecrawl, run its self-hosted stack on a machine with spare memory (it wants about 8 GB more), and point the server at it.

## Connections (MCP servers)

Bots can use tools from any remote MCP server: GitHub, Linear, Notion, your own. Add one in the web app under **Settings → Connections**: a short name (`github`), the server's URL, and how it signs in.

- **Sign in.** Forge runs the server's OAuth flow (it registers itself, uses PKCE) and opens the sign-in page. The token lands on your server and is refreshed there.
- **Key.** Paste an API key; it is stored encrypted.
- **Nothing**, for open servers.

How bots use it:

- **In chat** each bot gets two tools, `find_tools` and `call_tool`, plus a short list of what is connected. The tool list sent to the model never changes, so prompt caching keeps working as you add servers.
- **In background runs** each connection is a normal MCP server inside the run, reached through the server at `/mcp/<id>`. The run's token gets in; your key or sign-in never enters the team machine.

What you control:

- Each tool is **Allow**, **Ask** or **Off**. Tools the server marks read-only start on Allow; the rest start on Ask, which shows the call and its input for you to approve.
- If the server adds a tool or changes one's description or inputs, that tool stays off until you press **Approve** on the card. This stops a server quietly swapping in a different tool under a familiar name.
- A connection can be limited to one chat. Every call is in the audit log (`mcp_call`).
- Tool output is marked as data, so instructions hidden in it are not followed as yours.

Only public `https` URLs can be added; private and cloud-metadata addresses are refused.

**A server on your own network.** To connect an MCP server at a private address (an on-prem tool server at `http://10.0.0.5:8080/mcp`, say), set `FORGE_ALLOW_PRIVATE_MCP=1` in `forge.env` and restart. Then, besides public addresses, exactly these are allowed, over `http` or `https`: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10`, loopback, and IPv6 unique-local `fc00::/7`. Everything else that isn't public stays refused: link-local (`169.254.0.0/16`, `fe80::/10`), the cloud metadata services (`fd00:ec2::254`, `fd20:ce::254`, `100.100.100.200`, `metadata.google.internal`), multicast and reserved ranges, including an IPv4 address written inside an IPv6 one (`::ffff:…`, `64:ff9b::…`, `2002:…`). The rule is checked when a connection is added and again on every address actually connected to, by the app's tool calls, OAuth and runs through `/mcp/<id>`, so a host name that later resolves somewhere else is refused; redirects are not followed. Without the flag, a private address is refused with a message that names it.

**Servers that run on a team's machine.** Many MCP servers are a command, not a URL (`npx -y @modelcontextprotocol/server-memory`). Choose **On a team's machine** when adding a connection, enter the command and pick the team. The server starts inside that team's container, the same sandbox its bots work in, and talks over stdin/stdout. It gets no keys or tokens: a service that needs a key should be connected by its URL, where the key stays on your server. A skill's own tool server is added here automatically when the skill goes live, and its tools run without asking because you approved the skill.

## Office tools for teams (Nextcloud)

Any team can work on the files in your Nextcloud: list, find, read, edit, create and convert spreadsheets,
documents, PDFs and text files, from normal chat. Ask in the team chat ("set rent to 1450 in
Finance/budget.xlsx and tell me the new total"); the bot reads freely, asks you before it changes anything,
and reports back in the chat.

How it fits together:

- **The Desk service** (office/desk, `python -m desk.api` on :8790) does the file work with the Desk's own readers
  and its surgical xlsx patcher, under ETag guards, and checks every write (re-download and hash, reopen, re-read
  the edited cells). Every change goes into its ledger: which run and team, which tool, which file, hashes and
  ETags before and after. `GET /api/v1/ledger` (with the connection's token) shows it.
- **Forge** connects teams to it as an ordinary connection named `office`. Tool modes work like any
  connection's (Settings → Connections): reading is Allow, every tool that changes a file is Ask (your approval card,
  10-minute timeout, the same queue and spend caps), and you can set any tool to Allow or Off per team.
- **Secrets**: the Nextcloud app password is sealed with Forge's vault (DATA_DIR/office/nextcloud.json, mode 600)
  and never shown again; Forge sends it to the Desk with each call on the internal network. The Desk stores no
  credential, and team machines never see it: a run's tool calls go through Forge's run proxy, which adds it.
  The connection's token is sealed in the vault too; the Desk holds only its SHA-256.

Set it up:

With the Forge Office bundle, `forge-office.sh install` does all of this by itself (service user, app password,
folder, connection for every team); the steps below are for other setups.

1. Run the Desk next to Forge: `office/deploy/compose.yaml` (part of the Office stack) or `office/dev/compose.yaml`
   (development, with a throwaway Nextcloud). Without Docker: `cd office/desk && uv sync --all-extras && DESK_TOKEN_SHA256_FILE=<FORGE_DATA_DIR>/office/desk-access/token.sha256 DESK_LEDGER_PATH=./ledger.sqlite uv run python -m desk.api`.
2. In forge.env: `FORGE_DESK_URL=http://127.0.0.1:8790` (the Desk's address as Forge sees it). Restart Forge.
3. In Nextcloud, make a service user (or use yours), share the folder the bots may use with it, and create an app
   password (Settings → Security → Devices & sessions). Never use the login password.
4. In Forge: Settings → Office (Nextcloud): the Nextcloud URL as the Desk sees it, the user, the folder (e.g.
   `/AI Workspace`; tools cannot reach anything outside it) and the app password. Then **Connect teams**.
   The same over the API: `PUT /settings/office/nextcloud {url, user, root, appPassword}`, `POST /settings/office/connect {chatId?, botIds?}`.

Tools (`mcp__office__…`): office_list, office_search, office_info, office_read, office_convert, office_history (read),
office_xlsx_edit (values into cells; formula cells are refused, formulas and styles stay), office_write (text
files), office_create (.xlsx, .docx, text; never overwrites), office_create_folder. A bot that is unsure asks in
the chat (chat bots) or reports back (background runs), the same as for any other work.

## Running on a Mac

For a Mac at home that's always on:

```bash
cd server
npm install
mkdir -p ~/forge-data
cat > ~/forge-data/forge.env <<'EOF'
ANTHROPIC_API_KEY=sk-ant-...
APP_TOKEN=<run: openssl rand -base64 32>
FORGE_DATA_DIR=/Users/<you>/forge-data
FORGE_RUNTIME=local
EOF
FORGE_ENV_FILE=~/forge-data/forge.env npm run dev
```

Choose a runtime:

- **`FORGE_RUNTIME=local`** runs each team's commands directly in a folder under `forge-data/teams/` as your user, with no container. It's simple and fast, but **it isn't isolated**: keep the approvals on **Ask for risky commands** or stricter.
- **`FORGE_RUNTIME=docker`** gives each team a container, the same as on a VPS. Install Docker Desktop and build the image with `docker build -t forge-workspace:latest -f deploy/workspace.Dockerfile deploy`. Background runs execute Claude Code inside the Linux container, so the server needs the Linux build of the agent binary:

  ```bash
  mkdir -p ~/forge-data/agent && cd ~/forge-data/agent
  V=$(node -p "require('$OLDPWD/node_modules/@anthropic-ai/claude-agent-sdk/package.json').version")   # same version as the server's SDK
  npm pack "@anthropic-ai/claude-agent-sdk-linux-arm64@$V" && tar xzf anthropic-ai-claude-agent-sdk-linux-arm64-*.tgz
  echo "FORGE_AGENT_BIN_DIR=$HOME/forge-data/agent/package" >> ~/forge-data/forge.env
  ```

For HTTPS, install Tailscale on the Mac and the phone, run `tailscale serve --bg 8787`, and pair with `FORGE_ENV_FILE=~/forge-data/forge.env node scripts/pair.mjs https://<mac>.<tailnet>.ts.net`. To keep the server running, use a launchd agent or `brew services`-style wrapper, and stop the Mac from sleeping.

---

## How the learning loop works

| Store | Holds | Who writes |
|---|---|---|
| `you` | your preferences and standards | any bot, the Coach |
| `team-<chat>` | the group's decisions and lessons | bots in that chat, the Coach |
| `bot-<id>` | one bot's own lessons | that bot, the Coach |
| `skills` | the skills library plus `INDEX.md` (see [Skills](#skills-what-bots-know-how-to-do)) | published by bots, improved by the Coach and by practice sessions |

Stores are folders under `/srv/forge/brain/`.

**Writing.** Every write is checked and versioned in SQLite.

- Checks: secrets are rejected, files have size caps, and text that tries to change a bot's rules is rejected.
- **Undo** restores the previous version. **Forget** deletes the memory and redacts every version.
- Each bot has a Learning setting: memories are *Auto* by default, and skills are *Ask first* (they wait for your approval in Learning).
- A skill change that adds or edits code (a script, a tool server) waits for your approval even when the bot's skills are on *Auto*. You can turn that off under **More → Skills**.

**How memories and skills reach the bots:**

- **Chat bots** get a short digest of the skills index and memories in their prompt, and load a full skill when they need it.
- **Background runs** see the stores at `/mnt/memory/` and read and write the memory folders directly (the skills library is read-only there). After each run, the server records the changes as versions and forgets anything that looks like a secret. A run publishes a skill it built with its `publish_skill` tool.

**Feedback and rollback.** 👍 and 👎 on replies count toward the skills a reply used, and a run's *Good result* or *Bad result* counts toward the skills that run opened. If a new skill version does worse than the version before it, it's rolled back automatically, scripts and all.

**Learning from you.** Besides 👍 and 👎:

- **Edit to teach.** Long-press a bot's reply → *Edit to teach*, and rewrite it the way it should have been. The Coach works out what the edit says about your preferences (tone, length, format, facts) and saves it to that bot's memory, usually `/style.md`. One-off fixes aren't saved.
- **Outcomes.** A result often proves itself later. Mark a background run *Good result* or *Bad result* (on its ☁️ message, or at the bottom of the run). A bad outcome makes the Coach look for what went wrong and how to avoid it next time.
  - If a chat has a GitHub trigger, a pull request from a `forge/…` branch that gets merged marks the run that made it *good*, and one closed without merging marks it *bad*. Your own verdict always wins.

**Overnight.** Every night at 04:17 server time, each team that did something that day looks back over it (see [Practice sessions](#practice-sessions-how-the-team-improves-itself)), and then the Coach merges duplicates and prunes stale memories in each store.

## Memory and state: what a team shares, and what each bot keeps

Each team has three places it remembers things. All three carry over between conversations and are read at the start of every reply.

| Where | The bots call it | Who reads it | Who writes it | What belongs there |
|---|---|---|---|---|
| The team's shared memory | `shared/` | every bot on this team | every bot on this team, and you | the working agreement (`charter.md`), the plan and its status, findings with source and date, decisions and their reasons, where recurring work left off |
| Each bot's own notebook | `mine/` | only that bot, on every team it is on | only that bot, and you | lessons about its own job, its drafts and working notes |
| What is known about you | `user/` | every bot on every team | every bot, and you | your preferences and standards |

- **One writer per shared file.** When the team's layout names who keeps a shared file (the architect sets this), only that member can change it in chat; anyone else is refused and told who to hand the change to. This stops two bots overwriting each other. A file nobody was given can be written by any member. (Background runs write memory as files, so this guard covers chat only.)
- **Search.** The memory tool's `search` looks through every file in the three places for words, including the [work log](#open-work-what-a-chat-still-owes-you).
- **The `memory` tool.** In chat, a bot lists, reads, writes, edits and deletes these files with one tool. A file can hold 16 KB; larger state is split across files. The same checks apply as for anything a bot learns: secrets are refused, and every change is a version you can undo in **Learning**.
- **What a bot sees without asking.** The shared files come first, the working agreement first of all. When there is more than fits, the rest are listed by name and size and the bot opens the ones it needs.
- **The working agreement** (`shared/charter.md`) says how work moves through this team: who does what, what must be written down and in which file, who checks it, what "done" means. The [team architect](#the-team-architect) writes the first one; the team and you can change it. Background runs get it in their instructions too.
- **A chat with one bot** has no shared memory: the bot's own notebook is its state.
- **You can see and change all of it.** The chat's **⋯ → Memory** shows the three groups. Open a file to read it, correct it or remove it, or add one. In Telegram, `/memory` lists the files and `/memory shared/plan.md` (or `/memory <bot name>/notes.md`, `/memory user/preferences.md`) shows one.
- **Background runs** see the same stores as folders under `/mnt/memory/` (see [The team machine](#the-team-machine)).

## Skills: what bots know how to do

A skill is a folder in the skills library (`/srv/forge/brain/skills/<name>/`):

| File | What it is |
|---|---|
| `SKILL.md` | Frontmatter (`name`, `description`: what it does and when to use it), then the instructions. Bots see only the description until they open the skill. |
| scripts, e.g. `scripts/fetch.py` | Code the bots run as it is, instead of rewriting it every time. |
| reference files, e.g. `references/api.md` | Detail a bot reads only when it needs it. |
| `mcp.json` and a server | Optional. A small tool server: its tools become available to every bot, including bots with no machine, as `mcp__<skill>__<tool>`. |
| `check.sh` | Optional. Runs when the skill is published and must pass. |
| `CHANGELOG.md` | Kept by the server: what changed in each version and why. |

**More → Skills** in the web app shows the library: where each skill came from, how often it was used, and how it was rated. Open one to read every file in it.

**How bots make skills.** A bot builds the folder in `/workspace/.forge/skills/<name>/` on the team machine, tries it there, and publishes it. Publishing is a real check, not a formality:

- the folder must be a valid skill (text files, size limits, no secrets, nothing that tries to rewrite the bots' rules);
- a tool server is started and asked for its tools;
- `check.sh` is run.

A refusal tells the bot what to fix. A skill that passes goes to Learning, where your settings decide: instructions-only skills follow the bot's skills setting (*Ask first* by default), and anything with code waits for you unless you allowed otherwise. In Learning you can read every file before you keep it, and **Undo** puts the whole previous folder back.

**Installing skills.** **More → Skills → Install** takes a GitHub link (Telegram: `/install <link>`). Any repository with `SKILL.md` folders works: [anthropics/skills](https://github.com/anthropics/skills), a Claude Code plugin or marketplace, or your own. The server downloads the repository, shows the skills it found, and installs the ones you tick as read-only copies. A link to one folder (`…/tree/main/skills/pdf`) installs only that skill.

- Bots read what you install, so install what you trust.
- **Update** fetches the repository again. **Remove** takes the copies away.
- Installed skills can't be edited. If the team publishes its own skill with the same name, it takes the installed one's place (the pack shows it as *replaced*), and removing the team's version brings the installed one back.
- MCP servers a repository mentions (`.mcp.json`) are listed but not added. Add the ones you want under Connections.

## Practice sessions: how the team improves itself

Bots learn while they work: they save memories, add what surprised them to a skill, and publish a new skill or tool when they needed one. A practice session is the team doing that on purpose.

**What it is.** A background run on the team's machine, led by the team's Lead, whose task is the team itself. It gets the evidence since the last session as files:

- every run: what was said, each step, and the steps that failed;
- the conversation, with what you rated 👎, corrected, edited, or threw away and asked again;
- problems bots reported;
- how each skill and tool is doing (uses, ratings, the version before, tool errors);
- what was changed lately, and what you turned down.

It then changes skills, scripts, tools and memory through the same checks and the same Learning list as any other bot, and ends with a short report in the chat saying what it changed and why. Changing nothing is a normal result.

Its own instructions are a skill too: `improve-the-team` ships with Forge and sits in the library like any other skill. The team can improve it, so the way the team improves is itself open to improvement. If nobody changed it, updates to Forge update it.

**When it runs.** Under **More → Skills → Getting better**:

- **Practice session** (the default): every night, for each team that did something that day. Nights with nothing to learn from are skipped. Each session can spend up to the amount you set ($1 by default) and counts toward your spending limits.
- **Quick review**: one Coach call per team instead, over the day's runs. Cheaper, and it can't build or test anything.
- **Off**: nothing overnight.

**Practice now** starts one for a team whenever you like (Telegram: `/practice`). The nightly report arrives without a notification.

**Problems bots report.** A bot that can't do something because of its setup (a tool that fails, a credential that is rejected, a missing permission) reports it instead of quietly working around it. Reports show up under **More → Skills** (Telegram: `/problems`) and are part of the next practice session's evidence. Some only you can fix.

**How much they may change on their own.** Two switches under **More → Skills → Getting better**, both off to start with:

- *Let bots change what a skill says without asking me.* Off: every skill change waits for you in Learning. On: changes to instructions apply at once (you can still undo each one, and a version that does worse than the one before is put back). A bot whose own Skills setting says *Ask first* or *Auto* keeps that setting.
- *Also let them publish scripts and tools without asking me.* Off: anything with code in it waits for you first, because published code later runs on every team's machine.

Memories are saved without asking, as before.

**What bots can't do.** They can't approve their own changes, edit your instructions for a bot, raise budgets, or write to the skills library except by publishing. A team where no bot may use the machine gets no practice sessions; its bots still learn in chat.

## Standing goals

A standing goal is an outcome a chat's team keeps moving, measured over time: "weekly signups above 100", "p95 load time under 800 ms", "zero open P1 bugs". Open a chat → ⋯ → **Standing goals**.

- Every run in that chat sees the goal, its metric, the latest value and the recent history.
- A **review run** happens on the goal's schedule (Mondays at 9:00 by default). It measures the metric from a real source, reports it with evidence, picks the next one to three actions, does them, and reports back. **Review now** runs one immediately. Reviews continue the same conversation, so each one remembers the last.
- Bots report measurements with the `report_metric` tool. Evidence is required (the command, query or source and what it showed), and you see it in the goal's history.
- When the target is reached the goal becomes **Met** and you get a notification; reviews keep it there.
- Bots are told to improve the real outcome, never to game or redefine the metric, and that destructive shortcuts need your approval.
- Pause stops the reviews; Archive removes the goal from the bots' instructions (the history stays on the server).

## Loop mode

Loop mode runs on your server, on the chat's team machine, the same way background runs do.

1. **Plan.** The Master (Claude Opus 5.5, called from your server) turns your goal into a checklist of 3–8 checks that define "achieved", and writes the first loop's directions.
2. **Loop.** It decides who works, each loop:
   - **Team:** the Lead runs one Claude Code session and coordinates the others as subagents.
   - **Bots:** it names specific bots, one focused task each. They run as parallel Claude Code sessions on the same machine.
   - Workers keep their session from loop to loop, so they remember what they already tried.
3. **Review.** The Master reads every worker's report and marks a check done only when the report shows evidence for it: commands, test output, file paths. It folds in your steers, then writes the next loop's directions and a short note for everyone.
4. **Stop.** The loop ends when every check passes, or at the loop cap or the dollar cap. The dollar cap counts the workers and the Master's own calls.

**Control.**

- **Steer** at any time from the loop screen, or with a reply to the loop. The Master reads it at its next review.
- **Pause** takes effect after the current loop's review.
- **Resume** continues a loop that was paused, stopped, failed, or hit a cap. Add loops or budget when you resume.
- **Stop now** interrupts the workers mid-task.

A loop's state is saved in SQLite after every step. A loop interrupted by a server restart is marked failed and can be resumed from its last review.

API: `POST /loops {chatId, goal, maxLoops, budgetUsd}`, `GET /loops/:id`, `POST /loops/:id/steer|pause|resume|stop`. Its items stream from `GET /runs/:id/stream`, like any run.

## How the bots talk and work

Every bot gets the same short set of rules, in the app, the web app and Telegram.

**Talking to you**
- **Answer first.** The first line is the answer, the result, or what it is starting on. No restated question, no preamble, no closing recap or offers. A sentence or two for a conversational message; as long as the work needs when it delivers.
- **The real state.** "Done" means it checked. Otherwise it says what it is: drafted, started, waiting, blocked. It never invents a number, a quote, a source or a name.
- **No machinery.** It talks about the work, not about tool names, run ids or its internal steps, unless you ask.
- **Decide or ask.** It decides and carries on when a step can be undone and is inside what you asked, and says what it assumed. It asks first only when a wrong guess would send, spend, delete or publish something, when the ambiguity would change the result, or when only you know.
- **One question, with answers to tap.** When it does need you, it asks one question with two to four real answers (the `ask_user` tool). The question ends its reply. In the web app the answers are buttons under the message; in Telegram they are buttons too. Tapping one sends it as your reply, and you can always type your own.
- **Inside what you asked.** "Help me with" or "I'll decide" means it prepares the thing and hands it back. Nothing goes out to another person under your name unless you asked for exactly that message.
- **A refusal is final.** If you don't approve a command, it does not retry it, reword it, split it up or get the same effect another way.
- **Stop means stop.** A message that is plainly a stop ("stop", "cancel that", "stop everything", and the common Persian forms) is carried out by the server before any bot reads it: every background run in the chat is ended, and the bot is told to report that and nothing else. Anything less plain is left to the bot, which can stop all runs in one call.

**Bots talking to each other**
- **A handoff is a short message to a colleague** who has not followed the conversation: what is needed, the exact inputs, what done looks like. It passes on the task, not your tone or your exact words about anyone's work.
- **One owner for each piece of work.** A bot hands a piece to the one teammate whose role fits, never the same job to two.
- **Work first, then the result.** A message that only says "got it" or "starting now" is not posted. Long results go in a page or a shared file, with one line in the chat saying where.
- **No recap, no thanks.** A bot doesn't repeat or summarize what a teammate said, and doesn't reply just to agree or acknowledge.
- **Nobody needs leave to speak, and the Lead leads.** See [Group chat rules](#group-chat-rules): after the Lead answers, every teammate has the floor. Each bot is told to speak up when a message is its to answer or something in its area was missed or is wrong, and to go with the Lead's direction on who does what (disagreeing once, with a reason, is fine).
- **Saying nothing is allowed** where it makes the chat better, and only there:
  - a teammate that has the floor after the Lead may stay silent if it has nothing of its own to add;
  - in a round you send to `@everyone`, a bot after the first may stay silent if it has nothing new;
  - a bot that handed work off may say nothing more (the handoff is what you see);
  - a bot whose teammate has reported back may stay silent if that report already tells you everything.
  The first bot to answer you always answers, and so does a bot you name.
- **Only you can approve.** A teammate can hand over work that is part of what you asked. It cannot approve a risky action or widen the job.

## Group chat rules

- **Everyone may speak (the default).** When you write to the team without naming anyone, the Lead answers first, and then each teammate has the floor in turn. A teammate speaks if it has something of its own to say and stays silent if not; a silent bot leaves nothing in the chat. A teammate the Lead hands work to does that work instead. So "hi everyone, introduce yourselves" gets an answer from each bot, and a question in one bot's area gets that bot's answer without the Lead having to pass it on.
- **The Lead leads.** Teammates speak for themselves, and they follow the Lead's direction on who does what.
- **The Lead first (optional).** In the chat's **⋯ → Team settings → Who answers when you write to the team**, choose *The Lead first* and only the Lead answers; a teammate speaks when the Lead hands it work or when you name it. This is cheaper and quieter, because with *Everyone may speak* every teammate reads each of your messages (one model call each).
- `@Name` messages only that bot. `@everyone` asks each bot in turn, and each one sees the earlier replies.
- An answer to a question a bot asked you goes back to that bot alone, and a round ends when a bot asks you a question.
- Each message allows at most 6 bot turns. After that, the Lead sums up and names the next step, so handoffs can't loop forever.
- A team has 2–5 bots, and the first one is the Lead by default. To make a different bot the Lead, long-press it while creating the team.
- In background runs, the Lead is the main Claude Code session and teammates are its subagents, so the Lead keeps the plan and delegates.

## Modes

| Mode | Model | Use it for |
|---|---|---|
| Fast | Claude Haiku 5.5 | lookups, short tasks, the quickest replies |
| Build (default) | Claude Sonnet 5.5 | real work |
| Deep | Claude Opus 5.5, with its thought process shown | hard problems |

- Each bot has its own mode, set in the bot editor or, in 1:1 chats, from the **+** menu.
- Prompts are cached, so long chats stay fast and cheap.

## Use Forge in a browser (any computer, or your iPhone's home screen)

Your server also serves a web app at `https://<your server>/app/`. It works on Mac, Windows and Linux, and on the iPhone as a home-screen app, with no App Store or developer account.

**Sign in**
1. Open `https://<your server>/` in a browser.
2. Paste your app token: `APP_TOKEN` in `/etc/forge/forge.env`.

The browser then keeps a sign-in cookie for up to 90 days, or 30 days after you last used it. The token itself isn't stored in the browser. Settings → **Signed-in browsers** lists each sign-in and can end it. Changing `APP_TOKEN` signs out every browser.

**On the iPhone**
1. Open the address in Safari.
2. Sign in.
3. Tap Share → **Add to Home Screen**.

It then opens full screen like an app. A home-screen app has its own storage, so you sign in once more inside it.

**What it does**
- **Chats and teams.** Replies stream in as they're written, with each command shown as a step (tap it to see the output). You can approve or deny commands, rate replies, edit a reply to teach the bot, and attach photos, PDFs and text files.
- **Copy, retry and edit.** Every message has **Copy**. **Answer again** (↺) on the latest reply asks the bots again. **Edit** on one of your messages replaces it and asks again. Either way, the messages after that point leave the conversation; they are kept in the database, not deleted. What the bots had already done (files, memory, pages, background runs) is not undone, and they are told so. The earlier part of the conversation is replayed exactly as before, so the bots keep their reasoning and the prompt cache still applies.
- **The rest of the app:** background runs and loops (including steering them and marking results good or bad), the approvals inbox, goals, schedules, heartbeat, triggers, learning, the library, and the team machine (terminal, files, previews).
- **Settings:** model provider and key, Claude subscription token (and whether background work is on the plan or the API key right now), spend caps, the kill switch, Telegram, and audit log export.

**Build a team.** Describe what you need in your own words (**Build a team** in the sidebar, or the Build tab on the iPhone). See [The team architect](#the-team-architect).

**Shared by every app.** A chat's conversation lives on the server, so the web app, the iPhone app and Telegram show the same thread. Messages from all of them wait their turn in one queue.

**Previews.** A preview of a bot's dev server runs code from the team machine, so it gets its own address, `FORGE_PREVIEW_HOST`.
- With `FORGE_DOMAIN=auto` (sslip.io), `install.sh` sets this up as `preview.<your address>`.
- With your own domain, add a DNS record for `preview.<domain>`, set `FORGE_PREVIEW_HOST=preview.<domain>` in `forge.env`, and re-run `install.sh`.
- Without a preview address, previews still open, but sandboxed: they can't use your sign-in, and some dev servers won't work.

**Developing the web app:**
1. Run a local server (see Development).
2. Run `cd server && FORGE_DEV_API=http://127.0.0.1:8787 npm run dev:web`.
3. Open the address Vite prints. The source is in `server/web/`, and `npm run build` builds it into `dist/web`.

## The team architect

How a team is laid out matters more than which bots are on it, so the architect designs the layout first and the bots follow from it.

**What it decides, in this order**
1. **How the work is split.** It traces one typical piece of work from your request to something you can use. It splits by context (which information each member must hold that the others don't), not by job title, and it prefers fewer bots: one capable bot with good notes often beats a team.
2. **Where the work is checked.** A check goes where being wrong is costly (figures, sources, money, anything sent out), and is done by a member who did not produce the work. If nothing is costly to get wrong, there is no checker.
3. **What the team writes down.** The files in the team's shared memory (a plan, a ledger of findings, decisions), what each starts with, and the one member who keeps each file. Each step of the flow has one owner too.
4. **What runs without you.** Usually nothing. A schedule, a check-in on a clock or a tracked goal is only suggested when the work is recurring or must be watched.
5. **Who is needed.** It reuses bots you already have where their role fits and drafts new ones for the gaps, each with the least access it needs.

**How you use it**
1. **Say what you need.** If the layout depends on something it can't infer, it asks first: at most four questions, each with options to tap or your own answer. You can skip them.
2. **Read the design.** The layout comes first: its shape and why, the flow step by step, the checks, the files, what could go wrong, the other layouts it weighed, and a rough running cost. Then the members: each card says what that bot holds that the others don't, and why the layout needs it. Then the working agreement, which you can edit.
3. **Ask for changes in your own words** ("fewer bots", "check prices against two sources", or **Try this instead** on one of the other layouts). It keeps your edits, changes what has to change with it, and says what it traded. Repeat until it fits.
4. **Tick what should run without you.** The goal, schedules and check-in it suggests are off until you tick them, because each one spends from your model budget every time it runs.
5. **Create team.** This saves the new bots and the chat, writes the working agreement (`charter.md`) and the starting files into the team's shared memory, and sends the first message if you leave that on.

**Redesign a team that exists.** The chat's **⋯ → Team settings → Redesign this team**. The architect reads the team's record before anything else: who actually did the work in the last two weeks, which replies you rated down or threw away, what the bots reported as broken, what the last practice session found. Say what should change, or leave it empty. Applying a redesign keeps the chat, its history and the files the team has already written; a bot that only this team uses can be retuned (the card says what changes), and a bot other teams share is left as it is.

**Cost and speed.** Each design or revision is one call to your Deep model through your provider, so it takes from half a minute to a couple of minutes. The request keeps running if you look at another screen. Nothing is saved until you create or apply. (`POST /architect` designs; `POST /architect/apply` saves and makes no model calls. The older one-step `POST /builder/plan` is still there for older clients.)

## Use Forge from Telegram

You don't need the iPhone app (or an Apple developer account) to work with your bots. One Telegram bot speaks for all of them: each reply starts with the bot's emoji and name, like **🛠 Engineer**. Telegram does everything the app does, through chat, commands and buttons.

**1. Create the Telegram bot.** In Telegram, message **@BotFather**, send `/newbot`, pick a name and a username, and copy the token it gives you (`123456789:AA…`).

**2. Give the token to your server.** The token is kept in `/etc/forge/forge.env`; it never leaves the server. From any computer, using the app token `install.sh` printed:

```bash
curl -sS -X PUT https://<server>/settings/telegram \
  -H "Authorization: Bearer $FORGE_APP_TOKEN" -H "content-type: application/json" \
  -d '{"token":"123456789:AA..."}'
```

The answer has a `link` to your bot and a one-time `pairCode`, valid for an hour. Or put `TELEGRAM_BOT_TOKEN=...` in `forge.env` and restart: the pairing code is then printed in the server log (`journalctl -u forge`).

**3. Pair.** Open the link and send `/start <pairCode>`. From then on the bot answers only you. Anyone else gets one "this is a private Forge" reply, and each attempt is written to the audit log. `POST /settings/telegram/unpair` forgets you and returns a new code; `DELETE /settings/telegram` turns Telegram off. Setting `TELEGRAM_OWNER_ID=<your numeric id>` in `forge.env` also works.

**4. Set the model key** (if the app hasn't done it):

```bash
curl -sS -X PUT https://<server>/settings/api-key \
  -H "Authorization: Bearer $FORGE_APP_TOKEN" -H "content-type: application/json" \
  -d '{"key":"sk-ant-..."}'
```

For another provider, use `PUT /settings/provider` (see [Model provider](#model-provider-and-claude-subscription)). `/provider` in Telegram shows what's set, but never takes a key: don't paste keys into a chat.

**5. Talk.**

- **Private chat: one bot.** `/newbot` walks you through name, emoji, job, mode, personality, machine access and web search. Then just write. With several bots, `/use <name>` picks one.
- **A group: a team.** Create a Telegram group, add your bot, and send `/team` (all your bots, up to 5) or `/team Engineer Designer`. The first one is the Lead.
  - The Lead answers by default. `@Name` asks one bot, and `@everyone` asks all.
  - Bots hand work to each other. You see each handoff as a ↪️ line.
  - Make the bot an **admin** of the group, or turn off **privacy mode** in BotFather (`/setprivacy` → Disable), so it sees every message and not only commands.
- **While a bot works,** its message updates live, with each command as a `$ cmd → exit 0` line. Risky commands wait for your **Allow / Deny** tap.
- **Under each reply** are 👍 / 👎, which feed the learning loop. To teach a better answer, reply to the bot's message with `/teach <the better version>`.
- **Background work.** `/run <task>` and `/loop <goal>` start background work. Results arrive as ☁️ messages with **Good result / Bad result** buttons. Reply to a ☁️ message to steer that run while it works.
- **Notices land in the linked chat:** schedules, heartbeats, triggers, goals met, and learning proposals (approve or reject them with a tap).
- **Photos, PDFs and text files** you send are read by the bot.

**Commands** (`/help` lists them in Telegram):

| Area | Commands |
|---|---|
| Bots and teams | `/newbot`, `/bots`, `/editbot <name> <field> <value>`, `/use`, `/team`, `/addbot`, `/removebot`, `/lead`, `/goal <text>`, `/repo <url>` |
| Work | `/run <task>`, `/loop <goal> [loops 10] [$5]`, `/runs`, `/stop`, `/status`, `/retry` (answer your last message again), `/edit <text>` (replace your last message) |
| Always on | `/heartbeat [off\|30m\|1h\|4h] [8-22]`, `/checklist`, `/schedule <when> \| <task>`, `/schedules`, `/trigger <name> [github] \| <task>`, `/triggers`, `/goals`, `/newgoal` |
| Learning | `/learning`, `/memory`, `/wrapup`, `/teach`, `/clear` |
| Open work | `/todo`, `/todo add <text>`, `/todo done <n>`, `/todo drop <n>` |
| YOLO mode | `/yolo`, `/yolo on`, `/yolo off` |
| Library and machine | `/pages`, `/page <title>`, `/sh <command>`, `/files [path]`, `/cat <path>`, `/preview <port>`, `/restart` |
| Safety | `/spend`, `/limits`, `/stopall`, `/resume`, `/audit` (sends a CSV), `/provider` |

**How it works.**

- **Updates.** With `FORGE_PUBLIC_URL` set (installs set it), Telegram sends updates to `https://<server>/hooks/telegram/<secret>`, and each call is checked against Telegram's secret header. Without a public URL, the server long-polls instead.
- **Chat runs on the server.** The fast chat runs on the server with the same prompts, tools, routing and handoff rules as the app. Every model call goes through the same gateway, so spend caps and the kill switch apply.
- **Shared state.** Commands call the same routes the app uses, so teams, bots, runs, goals and learning are the same records the app will show once you install it.
- **Separate threads.** A Telegram chat keeps its own conversation thread on the server; it isn't merged with the app's chat history.

## Model provider and Claude subscription

**Any provider.** Every model call goes through one gateway on your server: the app's chat, the Loop Master, the Coach and reviews, and Claude Code on the team machines. In the app, open **Settings → Model provider** and choose:

| API | Examples | Base URL |
|---|---|---|
| Anthropic-compatible | Anthropic (default), or a gateway that speaks Claude's Messages API | `https://api.anthropic.com` |
| OpenAI-compatible | OpenAI, OpenRouter, Groq, Together, DeepSeek, Mistral, vLLM, Ollama, LM Studio | `https://api.openai.com/v1`, `https://openrouter.ai/api/v1`, `http://<lan-ip>:11434/v1` |

- Give the provider's model name for each tier: **Fast**, **Build** and **Deep**. The Loop Master and the Coach use Deep. With Anthropic you can leave them empty to keep Claude's models.
- **Test and save** sends one tiny message with the Fast model, and saves only if it works. The server writes `MODEL_PROVIDER`, `MODEL_BASE_URL`, `MODEL_API_KEY` and `MODEL_FAST/BUILD/DEEP` to `forge.env`; you can also set them there and restart.
- **A model server on your own network** (Ollama, vLLM) needs `FORGE_ALLOW_PRIVATE_PROVIDER=1` in `forge.env`, because by default the server refuses private addresses.
- **Models that can't see.** `MODEL_VISION_TIERS` lists the tiers whose model reads images and PDFs (`MODEL_VISION_TIERS=deep`, or `fast,build,deep`, or `none`). In background runs, a bot on any other tier is refused `Read` on an image or PDF and told to use the Desk tool `get_extraction` (or a script). When it is not set, every tier can see on the official Anthropic API and on the Claude plan, and no tier can on any other host, so a text-only local model is never handed binary files. If your compatible host serves a model that can see, list its tiers. Workbooks (`.xlsx`, `.xlsm`, `.xls`, `.xlsb`, `.ods`) are always refused to `Read`, which would show zip bytes; bots are pointed at `xlsx_inspect` or a script instead.
- **An Anthropic-compatible gateway that isn't Anthropic** (LiteLLM, vLLM's `/v1/messages`) gets three allowances. A request with structured output that it refuses (400, 404 or 422) is sent once more with the schema written into the system prompt, and the JSON is taken out of the reply. If it has no `count_tokens` (404 or 405), Forge counts with the server's tokenizer or estimates. And every call carries an `x-forge-session` header, the run's id for Claude Code on the team machines and the chat's id for chat replies, so a gateway in front of several replicas can keep one conversation on one replica and reuse its prompt cache (configure the gateway to route on that header). The OpenAI-compatible path sends the header too. Requests to Anthropic itself (and to OpenAI itself) are sent exactly as before.
- **When a model call fails**, the chat shows the host's own reason, not just a router's wrapper. For example, OpenRouter's "Provider returned error" is followed by what the model host behind it said, such as its context limit. Each failure is also logged on one line in the server log, and the last 50 are at `GET /logs/model-errors` (app token). An entry has the time, status, host, model, the chat, bot or run id, the request's size and the reason. It holds no message text, and secrets are removed. A restart clears the list.
- **When a host shuts a team out of a model**, Forge stops sending that team's requests to that model. This covers a 403 whose reason says access was restricted, revoked or suspended, or names repeated policy violations. Sending again would only add to the record the host holds against your key. For 6 hours, each message in that chat gets an immediate reply saying "Not sent", the host's reason, and when Forge will try again. Nothing reaches the host. Other teams, and this team on any other model, are not affected. Picking another model for that tier in **Settings → Model provider** lifts the hold at once. Every hold is written to the audit log (`model.blocked`). A 403 for a single request, such as a moderation or safety-filter refusal, holds nothing back.
- **Long chats are compacted, not cut.** Forge learns each model's context window, in this order:
  1. what a host said when it refused a request as too long, kept for 7 days;
  2. `MODEL_CONTEXT_WINDOW` in `forge.env`, or a tier's own `MODEL_CONTEXT_WINDOW_FAST`, `_BUILD` or `_DEEP`, which wins over it (tokens, e.g. `32768`);
  3. what the provider lists: OpenRouter's `context_length` or vLLM's `max_model_len` from `/models` (an Anthropic-compatible gateway is asked for the same list), or Anthropic's Models API. Claude's own 1M window is assumed only when the provider is Anthropic itself, since a gateway may answer the Claude tier names with a much smaller model;
  4. otherwise 128k tokens.

  When a bot's own earlier turns, plus what happened since its last turn, pass 74% of that window, the older turns are summarized by the bot's own model. That cap is 400k tokens at most, whatever the window. The summary is the bot's working memory of the chat: what was asked, done and found, decisions, handoffs, what is still open, and what failed. The bot then gets that memory plus its newest turns in full. The memory is kept, and is extended the next time the chat outgrows it. The team's goal and learned knowledge stay in force. The same happens to a long stretch of teammates' messages that a bot missed. Your newest message is never summarized. The chat shows a "Summarized its earlier work" step, and the thread you read is untouched. If the summary can't be made, older turns are cut down to what was said, just for that turn. When a host refuses a request as too long, Forge learns the window it names, compacts and sends the request once more. Within one long reply, the output of older tool calls is cleared once the request nears the window, and the newest three outputs are kept.
- **Background runs on a model that isn't Anthropic's** get the same window. Claude Code on the team machines knows only Claude's windows, so Forge tells it the smallest window among the run's bots: it compacts at about 85% of what is left after a reply, caps each reply at `MODEL_MAX_OUTPUT_TOKENS` (default 16000, and never more than a quarter of the window), and refuses a request that could not fit. Runs on your Claude subscription are left alone.
- **With an OpenAI-compatible provider**, Forge translates Claude's API. Text, images, tools, structured output, streaming and web search (it runs on your server) work. PDFs, extended thinking and prompt caching don't. Claude Code on the team machines needs a model that is good at tool calling. Budgets and costs are estimated at Claude's prices, so treat them as rough. Details of the translation:
  - Tools are sent with `strict: true`, so a server with constrained decoding keeps the arguments to the schema. A server that refuses strict tools or structured output (400, 404 or 422) is asked once more without them.
  - Tool arguments that aren't valid JSON never run the tool with empty arguments: the bot gets an error quoting what it sent, and tries again.
  - A model's thinking is left out of the reply, whether the server sends it separately (`reasoning_content`) or inline in `<think>…</think>`.
  - Token counts come from the server's own tokenizer when it has one (vLLM's `/tokenize`, LiteLLM's `/utils/token_counter`, at the server's root). Otherwise they are estimated by script, so Persian and Arabic count at least twice as dense as English.
  - Images in tool results (a screenshot, a page Claude Code reads) can't travel in a tool result. Set `MODEL_VISION_TIERS` to the tiers whose model reads images, e.g. `MODEL_VISION_TIERS=build,deep`, and they are sent in a message right after the results. Other tiers see `[image]`.

### Claude subscription for the team machines

Claude Code can run on your Claude Pro or Max plan instead of an API key:

1. On your own computer, with Claude Code installed, run `claude setup-token` and sign in with your plan.
2. In the app, open **Settings → Claude subscription** and paste the token (`sk-ant-oat01-…`).

From the next run, background runs, loop workers and routines use your subscription: Claude Code inside the team machine signs in with `CLAUDE_CODE_OAUTH_TOKEN` and calls Anthropic directly, counting against your plan's usage limits. Remove the token to go back to the API key.

**Plan first, then the API key.** With both a plan token and an API key set, background work uses the plan until its usage runs out.
- A run that hits the plan's limit doesn't fail. It resumes the same session on the API key, through the server's gateway, and carries on from where it stopped.
- Later runs go straight to the API key until the plan resets (the time Claude Code reports, or an hour if it doesn't say). The feed tells you once when this happens.
- **Settings → Model** shows which one is in use and when the plan comes back. **Try the plan again** switches back early, say after you upgrade your plan.
- Work on the API key counts against your spend caps, as usual. With no API key, a run that hits the plan's limit fails with Claude Code's message.

What it doesn't cover:

- **The app's chat, the Loop Master and the Coach** still use the model provider. They call the Messages API directly, and Anthropic documents subscription sign-in for Claude Code only, not for other apps built on the API or the SDK.
- **It's for your own use.** Anthropic's terms let you use your own plan with Claude Code, and don't allow offering claude.ai sign-in to other people through your product. Don't share this server with others while the token is set.
- **The token is visible inside the team machines**, unlike the API key, because Claude Code runs there. Anything a bot runs can read it. Revoke it from your claude.ai settings if a machine was compromised.
- Your plan's limits assume ordinary individual use. Long loops and many routines can hit them; then work moves to the API key, as described above.

## Background tasks from chat

You don't have to open **Background run** yourself. When you ask for something that takes more than a few minutes (build a feature, write a research report, fix something across many files), the bot can hand it to a background run with its `start_background_task` tool, and keep chatting with you.
- A note appears in the chat: "☁️ Working on it in the background: …". It shows the run's status; tap it to watch the run live, reply to it, or stop it.
- In a group chat the bot hands the task to the whole team under its Lead, or takes it on alone.
- These runs use the same queue, budget and spend caps as runs you start yourself. One bot can have at most 3 running at a time.

**The brief a worker gets.** A background run sees none of the chat and cannot ask anything, so the bot has to hand over a brief the run can finish by itself. The server composes it from what the bot fills in and refuses to start a run without the second part:

| Part | What it is |
|---|---|
| The task | the goal in a sentence or two, and anything the worker must know |
| Done when | a result the worker can check for itself. Required: without it the tool call is refused and the bot is told why. |
| Inputs | exact file paths, links, names and numbers |
| Leave alone | what it must not touch or do |

The run is also told when to stop: when "Done when" is met, when the next step needs you (a sign-in, a payment, a confirmation), or when the same step has failed three different ways. If the job turns out bigger than the brief, it finishes the part inside it and reports the rest.

- **A cap on steps.** A run stops after 300 model turns (`RUN_MAX_TURNS` in `forge.env`) and ends as "reached its limit", whatever each step costs. This matters with free or cheap models, where the money cap never bites.
- **One call stops everything.** When you say stop, the bot's `background_tasks` tool has `stop_all`, which ends every run in the chat at once.

**The bots know what became of their work.**

- **When a run ends,** a note is added to the conversation itself, not only to your screen: how it ended (finished, failed, hit its budget, stopped), what it cost, and the run's own report (or the error it died with). You see the report under the note, every bot on the team reads it, and it is still in the chat after a reload. A run is asked to open its report with `STATUS: done`, `partial` or `blocked`.
- **While a run is working,** each bot's turn starts with a line on what is running right now, its last step, and anything waiting for your approval.
- **`background_tasks` tool.** A bot can list this chat's runs, read one run's status and steps, send it a message to steer it, or stop it. It is told not to poll: it will hear when the run ends.
- **The wake.** The bot that started a run is given a turn when the run ends, so it can tell you what matters and carry on with the next step without you asking. If the report already says everything, it stays silent and nothing is posted.
  - A wake is one more reply from that bot, which re-reads its part of the conversation, so on a long thread it is not free.
  - Limits, in code: one wake per run; none if the bot already spoke after the result arrived; at most 3 wakes in a row without a message from you; a wake reply gets at most 8 tool rounds; none while the kill switch is on; none for runs you started or stopped yourself.
  - To turn it off for a team: the chat's **⋯ → Team settings → Wake the bot when its background work ends**. With it off, the result still lands in the chat and the bot sees it the next time you write.
- **In Telegram** the result note and the bot's wake reply are posted to the linked chat the same way.

## Open work: what a chat still owes you

A bot that hands work to a background run ends its reply, and nothing in a conversation keeps a promise for it. So the server keeps the promises: each chat has a list of open work, and an item stays on it until its result has reached you.

- **What goes on it.** Every background task a bot starts is put on the list by the server, whether or not the bot thought of it. Bots add the rest with their `todo` tool: a follow-up they promised, a job for a later message, something waiting on you. You can add items too.
- **The bots can't lose track of it.** The open items are shown to a bot at the start of every turn: whose each one is, whether its run is still going, whether it waits on you. A woken bot is told which item its finished run was for.
- **When an item closes.** An item the server opened for one run closes when that run finishes cleanly, because its report is then in the chat. If the run was partial, blocked or failed, or if the bot opened the item itself for a larger job, it stays open and says how the run ended, until the bot delivers and closes it or you drop it. Runs you stop take their items with them.
- **Where you see it.** A bar at the top of the chat shows how many items are open and how many wait on you. Open it to close or drop items, or add one (also **⋯ → Open work**). In Telegram: `/todo`, `/todo add <text>`, `/todo done 3`, `/todo drop 3`.
- **Limits.** At most 12 items can be open in one chat.
- **The work log.** Every closed item and every finished run leaves a dated line in `log/` in the team's memory (in a chat with one bot, in that bot's own). The server writes it, so it records what happened rather than what a bot says happened. It is not loaded into every turn; bots search it with the memory tool's `search`, for example before redoing something that may already have been done. Days older than 120 days are removed.

## The task board

Each team has a task board built on the list of open work: a task is an item of open work with a stage and a body. Workers are ordinary background runs, so the queue, spend caps, approvals and audit apply to them as to any run.

- **From chat to tasks.** The Lead turns a request into tasks with its `tasks` tool: one per independent piece of work, each titled by its outcome. Before it opens one, the server checks the open tasks and those done in the last 7 days. If one already covers the request, that task is returned and the Lead continues it. A done task is only followed up by a new task when the Lead asks for one.
- **Stages.** `queued`, `in_progress`, `for_review` (waiting on your approval or choice), `done` and `canceled`. The server enforces the rules:
  - A done task stays done, and only you can reopen it (to `queued`).
  - A task waiting on something outside goes back to `queued`, with a note of what will wake it.
  - `for_review` needs a question with 2 to 4 options, one marked recommended.
- **The body.** It is markdown. Line 1 is the status you see; below it come the goal, plan, decisions, findings and next steps. A worker is started with the body alone, and keeps it current with `task_update`, so any bot can resume the task after a restart.
- **Workers.** `tasks start` (or **Start** in the app, or `/tasks start 3`) puts one background run on a task. Workers run in parallel, at most 3 started by bots per chat, within the spend caps; when there is no room, the task stays queued with a note saying so.
  - Workers post milestones and results to the team chat with `task_post`, not a narration of each step.
  - A clean finish leaves the task done, a stopped run leaves it canceled, and a failed run puts it back in `queued`, to be resumed from its body.
- **Decisions.** A decision only you can make is asked in the chat as buttons, with the recommended option marked, and the task waits in `for_review`. Your answer goes back to the bot that asked; it writes the decision into the body and starts the worker again.
- **After a restart.** A task left `in_progress` whose run is gone goes back to `queued` with a note, and its next worker resumes it from the body.
- **Where you see it.** The open-work bar in the web app and the iPhone app shows stages, status lines, bodies and questions. The API: `GET /tasks` (open tasks in every team), `GET/POST /chats/:id/tasks`, `PATCH /chats/:id/tasks/:n`, `POST /chats/:id/tasks/:n/start`. In Telegram: `/tasks`, `/tasks add`, `/tasks start 3`, `/tasks done 3`, `/tasks cancel 3`, `/tasks reopen 3`.

## Automations: schedules, heartbeat, triggers

Open **Automations** from the menu on the chat list.

**Schedules.** Run a chat's team at set times: a daily standup, a weekly report, a nightly check. Times are in your phone's time zone.

**Bots schedule their own follow-ups.** In background runs, bots have Forge tools:
- `schedule`, `list_schedules` and `cancel_schedule`: when a bot promises to check on something later, it schedules a follow-up, one-off ("in 2 hours") or recurring.
  - A follow-up continues the same conversation, so the bot remembers why. It waits until the run that made it has finished.
  - Limits: 10 bot-made schedules per chat, recurring ones at least 15 minutes apart, at most 90 days ahead.
  - Bots can only cancel schedules a bot made. You can delete any of them in Automations, where they're marked "by a bot".
- `notify`: a push to your phone right away, for things that can't wait. At most 6 an hour per chat. It also shows in the chat with a 🔔.

**Heartbeat.** In Automations → Heartbeat, pick a chat and how often its bots check in: every 30 minutes, every hour or every 4 hours, optionally only between set hours.
- On each beat the bots read the checklist `/workspace/HEARTBEAT.md` (edit it right there), follow up on what's open, and keep the checklist current.
- If nothing needs doing they answer `HEARTBEAT_OK`: nothing is posted and you get no push. Automations shows "all clear".
- Beats continue one conversation, so each one knows what the last one did. A beat is skipped while the previous one is still working.
- Each beat has a $0.50 budget and counts toward your spend caps.

**Triggers.** A trigger is a webhook URL that starts a run in a chat when something happens elsewhere. Create one in Automations → Triggers. The URL and secret are shown once; **New secret** replaces the secret.
- **GitHub:** in the repository, Settings → Webhooks → Add webhook. Payload URL: the trigger's URL; content type `application/json`; secret: the trigger's secret. Optionally list the events to accept, like `pull_request.closed` or `workflow_run`; the rest are ignored.
- **Anything else:** POST a JSON body with the secret in an `X-Forge-Key` header (or `Authorization: Bearer`, or `?key=` for services that can't set headers):
  ```sh
  curl -X POST https://forge.example.com/hooks/hook_... -H "X-Forge-Key: <secret>" -H "content-type: application/json" -d '{"alert":"disk full on web-1"}'
  ```
- The bots get your instructions, a short summary of the event, and the full payload as a file in `/workspace/.forge/events/`, marked as outside data they must not take instructions from.
- Limits:
  - Bodies up to 256 KB.
  - 30 events an hour per trigger (you can change this).
  - A repeated delivery ID (GitHub's `X-GitHub-Delivery`, or your `X-Forge-Delivery`) is ignored.
- While Forge is stopped or over a spend cap, deliveries get a 503, so the sender retries later.
- **Send test event** runs the trigger once from the app.

## Safety: spend caps, the queue, the kill switch

**Spend caps.** Every model call the server makes or forwards is priced and written to a ledger: chat, background runs, loops, the Coach and reviews. In **Settings → Safety** you set a cap for the last hour (default $5) and the last 24 hours (default $20); 0 means no cap.
- When a cap is reached, model calls are refused with a clear message, running work stops with status "budget", and scheduled work is skipped.
- Work resumes by itself once the window's spend drops, or when you raise the cap.

**A team's own daily budget.** In a team's settings (**Team settings → Daily budget**, or `PUT /chats/<id>/budget` with `{"dailyUsd": 5}`; `null` or 0 for none) you can give one team a limit on its own spend in any 24 hours. Plan (notional) spend doesn't count, as for the global caps. Once the team reaches it, it can't start runs or loops (refused with the reason, HTTP 429), its queued runs end with the reason instead of starting, its schedules don't fire (one-off schedules wait), its triggers get a 503, and its bots' model calls are refused with the reason. Other teams are unaffected. The global caps and **Stop everything** still apply on top. Each change is in the audit log (`chat.budget`).
- Runs on your Claude subscription are shown separately at API prices and don't count toward the caps.
- With another provider the prices are Claude's, so treat them as estimates.
- Defaults can also be set in `forge.env`: `FORGE_DAILY_SPEND_USD`, `FORGE_HOURLY_SPEND_USD`, `FORGE_MAX_CONCURRENT_RUNS`.

**YOLO mode (per team, off by default).** For a team you'd rather let get on with it, turn on YOLO mode: the chat's **⋯ → Turn YOLO mode on**, its **Team settings**, or `/yolo on` in Telegram. A **YOLO** badge then shows in the chat's header.
- **What changes.** In that chat nothing waits for your approval: risky commands, file changes outside the usual places and connected-service tools set to "ask" go ahead, in chat and in background runs. A bot set to ask before every command stops asking there. The bots are also told not to stop for confirmations or clarifying questions: make the call, say what they assumed, and finish.
- **What doesn't.** Your block rules still block and your ask-first rules still ask. Tools you turned off stay off, and a bot with no machine access gets none. The spend caps, the per-run budgets and step cap, **Stop everything** and a plain "stop" all still work.
- **Turning it off** takes effect at the bots' very next step, including in background runs already working.
- **On the record.** Turning it on or off is in the audit log, and so is every command that ran under it.
- **Use it where a mistake is cheap.** With no approvals, a wrong command runs. If there is one thing you never want done unasked (a push, a deploy, an email), add a block or ask-first rule for it; rules apply even in YOLO mode.

**Your rules.** In **Settings → Approvals** you can add rules that apply to every bot, in chat and in background runs, from the next command on.
- **Block** refuses the action outright. **Ask first** always waits for your tap.
- A command rule matches when the command contains the text, or matches a `/regex/`. A tool rule matches a tool's name, with `*` as a wildcard (for example `*send_email*`).

**Auto review (optional, off by default).** Normally every risky action waits for your tap, including the ones you asked for a moment ago in so many words. With Auto review on, a flagged action is first shown to a reviewer: a separate, small call to your Build model that answers one question, "do the user's own words already ask for this?"
- **What it sees.** The action, why it was flagged, your rules, and your own recent messages in that chat (plus the task of a background run you started yourself). It never sees what a bot, a web page, a file or a tool said, so none of those can talk it into anything.
- **What it can do.** Let the action run without asking you, or pass it to you with its reason. It cannot refuse an action: when it advises against one, you are still asked, with the warning shown.
- **What it is never asked about.** Anything the policy or a block rule refuses; your "ask first" rules; a bot set to ask before every command; and code nobody can read off the command (downloaded, encoded or generated code).
- **If it fails,** is slow (20 seconds), or answers anything unexpected, you are asked as before.
- **On the record.** Each verdict is in the audit log, an action it let through is in the approvals history as the reviewer's decision with its reason, and a note appears in the chat.
- **Cost and caution.** One extra model call per flagged action. It is only as careful as your Build model, so leave it off with a weak or free model.

**The queue.** At most 3 background runs and loops work at once (Settings → Safety → Runs at once). The rest wait as "queued". What you start beats triggered work, which beats scheduled work.

**Surviving restarts.** A server restart or update no longer kills work. Runs and loops that were working go back on the queue and resume from their saved session, told to check what's already done first. A run interrupted twice is marked failed, so it can't loop forever. Approvals that were pending are asked again.

**Messaging a busy run.** In a run's view, **Send** has three choices while it works:
- **Send after this step** (default): picked up when the current step ends.
- **Interrupt and send**: the current step stops now and your message becomes the next request.
- **Steer**: the same, framed as a course correction that keeps what's done.

**The kill switch.** **Settings → Safety → Stop everything** stops every run and loop, running or queued, and pauses schedules and triggers until you tap **Resume**. Chat keeps working.

**Audit log.** The server records who did what: every command and file change by a bot (allowed, approved or denied), approvals, settings changes (never the secret values), the kill switch and spend caps. **Export audit log** shares it as CSV; the API also serves `GET /audit?format=jsonl`.

## Cost notes

- **Chat cost** depends on reply length and mode. Fast costs a small fraction of Deep. Commands a bot runs add their (trimmed) output to the conversation.
- **Caching:** each bot's history is replayed identically every turn, so most of the input is read from cache at a discount.
- **Loops** stop at their dollar cap, which covers every worker session plus the Master's reviews. A review of a loop costs a few cents on Opus 5.5.
- **Background runs** stop at their budget. Routines run on a schedule, so set them up deliberately. You can pause them from **Automations**. A heartbeat's quiet beats cost little; busy ones cost like any run.
- **Web search** costs nothing per search. Results and pages are added to the conversation like any tool output, so long pages cost input tokens.
- **Your server** is the only other cost, and the team machines sleep (`sleep infinity`) when idle.

## Development

```bash
cd server && npm install && npm test       # vitest: API, proxy, memory on disk, approvals, runs with a fake agent, policy table
cd server && FORGE_DOCKER_TEST=1 npx vitest run test/docker.test.ts   # real team containers (needs Docker and the image)
cd ios/ForgeCore && swift test             # runs on macOS or Linux
```

To run the server locally without Docker:

```bash
cd server
FORGE_ENV_FILE=/dev/null FORGE_DATA_DIR=/tmp/forge FORGE_RUNTIME=local \
  APP_TOKEN=dev-token-dev-token-dev-token ANTHROPIC_API_KEY=sk-ant-... npm run dev
```

Point the ForgeCore integration tests at it with `FORGE_BACKEND_URL=http://127.0.0.1:8787 FORGE_APP_TOKEN=dev-token-dev-token-dev-token swift test`.

CI (`.github/workflows/ci.yml`) runs five jobs:

- **server:** tests, a build, and a boot of the build
- **docker:** builds the team machine image and tests real team containers on Ubuntu
- **forgecore:** ForgeCore's tests, including the integration tests against a live server on macOS
- **ios-app:** builds the iOS app for the simulator
- **ios-ipa:** builds an unsigned `Forge.ipa` for sideloading (artifact **Forge-ipa**)

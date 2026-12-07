# Setting up Forge

Forge has two parts:

- **The backend** is a Cloudflare Worker you deploy to your own account. It holds your Anthropic API key, streams chat replies, runs cloud bots, and stores what the team learns.
- **The app** is a native iPhone app that you build with Xcode.

Your API key never leaves the Worker. The phone only holds a pairing token for your Worker.

**Time:** about 20 minutes.

**You need:**

- an Anthropic API key from [console.anthropic.com](https://console.anthropic.com)
- a free Cloudflare account
- a Mac with Xcode 16 or later
- an Apple Developer account, only if you want push notifications

> **Billing.** A Claude Pro or Max subscription can't power third-party apps, so Forge uses the Claude API.
> - API usage is billed per token on your Console account.
> - Cloud runs (Managed Agents) also bill session runtime. Each run has a dollar budget and stops when it's spent ($2 default, `RUN_BUDGET_USD`).

---

## 1. Deploy the backend

```bash
cd backend
npm install
npx wrangler login

# database
npx wrangler d1 create forge          # copy the database_id into wrangler.toml
npm run db:migrate

# secrets
npx wrangler secret put ANTHROPIC_API_KEY
npm run deploy                        # prints https://forge-backend.<you>.workers.dev
```

Next, pair your phone. This script creates a random `APP_TOKEN`, stores it as a Worker secret, and prints a link:

```bash
node scripts/pair.mjs https://forge-backend.<you>.workers.dev
```

Keep the `forge://pair?...` link private. Anyone with it can spend on your API key. To rotate it, run the script again.

Check that the backend is up:

```bash
curl -H "Authorization: Bearer <APP_TOKEN>" https://forge-backend.<you>.workers.dev/health
# {"ok":true,"apiKey":true,"webhooks":false,"push":false}
```

Chat works at this point. The next two steps turn on cloud results and pushes.

## 2. Cloud runs: register the webhook

Cloud bots run as Claude Managed Agents sessions. Anthropic tells the Worker when a run finishes or needs you.

1. In the Claude Console, open **Settings → Webhooks** and add the endpoint `https://forge-backend.<you>.workers.dev/webhook`.
2. Subscribe it to these events:
   - `session.status_idled`
   - `session.requires_action`
   - `session.budget_reached`
   - `session.status_terminated`
   - `deployment_run.started`
   - `deployment_run.succeeded`
   - `deployment_run.failed`
3. Copy the signing secret, then store it:

   ```bash
   npx wrangler secret put ANTHROPIC_WEBHOOK_SIGNING_KEY
   ```

The Worker rejects any webhook with a bad signature, and it ignores duplicate deliveries.

**Optional: project repositories.** Cloud bots can work in a GitHub repo and push to `forge/<task>` branches. They never push to the default branch.

1. Create a fine-grained token with *Contents: read and write* on that repo.
2. Store it:

   ```bash
   npx wrangler secret put GITHUB_TOKEN
   ```

3. In the app, open the chat menu and choose **Project repo**.

## 3. Push notifications (optional)

Skip this step if you don't have an Apple Developer account. Without it, cloud results show up when you open the app.

1. At [developer.apple.com](https://developer.apple.com), go to **Certificates, IDs & Profiles → Keys**. Create a key with **Apple Push Notifications service**, then download the `.p8` file.
2. Store the key and its details:

   ```bash
   npx wrangler secret put APNS_KEY_P8      # paste the whole .p8 file, including BEGIN/END lines
   npx wrangler secret put APNS_KEY_ID      # the key's 10-character ID
   npx wrangler secret put APNS_TEAM_ID     # your team ID
   npx wrangler secret put APNS_BUNDLE_ID   # must match the app's bundle ID (step 4)
   ```

3. `APNS_SANDBOX = "true"` in `wrangler.toml` is right for builds run from Xcode. Set it to `"false"` for TestFlight or App Store builds, then redeploy.

## 4. Build the app

```bash
brew install xcodegen
cd ios
xcodegen generate       # creates Forge.xcodeproj from project.yml
open Forge.xcodeproj
```

1. In `project.yml`, set `bundleIdPrefix` and `PRODUCT_BUNDLE_IDENTIFIER` to your own reverse-DNS names (for example `com.yourname.forge.app`). Run `xcodegen generate` again afterwards.
2. In Xcode, under **Signing & Capabilities**, pick your team. If you have no paid account, remove the Push Notifications capability; everything else still works.
3. Run the app on your iPhone. Paste the pairing link, or open it from Notes or Messages, and tap **Connect**.

## 5. Try it

1. Tap **New chat**, then **Build Team**. You get a Lead, an Engineer, a Researcher and a Critic.
2. Tap the goal bar and lock a goal, for example "Ship a landing page for my app this week".
3. Send "Plan it." The Lead writes a **Plan** page (open it from **Library**) and hands work to teammates. Each handoff shows up as a chip in the chat.
4. Talk to one bot directly with `@Engineer …`, or ask everyone at once with `@everyone status?`.
5. Long-press a reply and tap **Needs work** to correct it. Corrections become memories the team uses from then on.
6. Choose **Run in cloud** and lock your phone. You get a push when the team finishes or needs approval.
7. Choose **Wrap up & learn** when a task is done. The Coach reviews the chat and proposes memories and skills, which appear in **Learning**.

---

## How the learning loop works

| Store | Holds | Who writes |
|---|---|---|
| `you` | your preferences and standards | any bot, the Coach |
| `team-<chat>` | the group's decisions and lessons | bots in that chat, the Coach |
| `bot-<id>` | one bot's own lessons | that bot, the Coach |
| `skills` | reusable procedures plus `INDEX.md` | proposed by bots, written by the Coach |

**Writing.** Every write goes through the Worker.

- Each write is checked: secrets are rejected, files have size caps, and text that tries to change a bot's rules is rejected.
- Each write is versioned, so **Undo** restores the previous version and **Forget** deletes the memory and redacts every version.
- Each bot has a Learning setting: memories are *Auto* by default, and skills are *Ask first* (they wait for your approval in Learning).

**How memories and skills reach the bots:**

- **Chat bots** get a short digest of the skills index and memories in their prompt, and load a full skill when they need it.
- **Cloud bots** get the stores mounted as folders at `/mnt/memory/` and read and write them directly.

**Feedback and rollback.** 👍 and 👎 on replies count toward the skills a reply used. If a new skill version does worse than the version before it, it's rolled back automatically.

**Nightly cleanup.** Every night at 04:17 UTC, a Worker cron has the Coach merge duplicates and prune stale memories.

## Group chat rules

- With no `@mention`, the Lead answers, and only the bots it hands work to reply after it. This is cheaper and calmer than having every bot read every message.
- `@Name` messages only that bot. `@everyone` asks each bot in turn, and each one sees the earlier replies.
- Each message allows at most 6 bot turns. After that, the Lead sums up and names the next step, so handoffs can't loop forever.
- A team has 2–5 bots, and the first one is the Lead by default. To make a different bot the Lead, long-press it while creating the team.

## Modes

| Mode | Model | Use it for |
|---|---|---|
| Fast | Claude Haiku 5.5 | lookups, short tasks, the quickest replies |
| Build (default) | Claude Sonnet 5.5 | real work |
| Deep | Claude Opus 5.5, with its thought process shown | hard problems |

- Each bot has its own mode, set in the bot editor or, in 1:1 chats, from the **+** menu.
- Prompts are cached, so long chats stay fast and cheap.

## Cost notes

- **Chat cost** depends on reply length and mode. Fast costs a small fraction of Deep.
- **Caching:** each bot's history is replayed identically every turn, so most of the input is read from cache at a discount.
- **Cloud runs** bill tokens plus session runtime and stop at their budget. Routines run on a schedule, so set them up deliberately. You can pause them from **Routines**.

## Development

```bash
cd backend && npm test            # vitest; the Anthropic SDK is faked, D1 runs on node:sqlite
cd ios/ForgeCore && swift test    # runs on macOS or Linux
```

CI (`.github/workflows/ci.yml`) runs both test suites and builds the iOS app on macOS.

To run the backend locally:

```bash
cd backend
echo 'ANTHROPIC_API_KEY=...' > .dev.vars
echo 'APP_TOKEN=<24+ chars>' >> .dev.vars
npx wrangler d1 migrations apply forge --local
npm run dev
```

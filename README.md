# Forge

**Forge** is an iPhone app for teams of focused Claude bots that build toward one goal, inspired by the persistent group-chat bot teams of Grok Bot.

- **Builders, not chatbots.** Every bot follows the same core rules:
  - lock onto the goal
  - take the shortest path
  - write complete, runnable work
  - no filler
  - end each reply with the single next action and who owns it
- **Group chats.** You plus 2–5 bots in one thread:
  - A Lead plans, keeps a living **Plan** page, and hands work to specialists. Each handoff shows in the chat.
  - `@mention` a bot to talk to it directly, or use `@everyone`.
  - A hop limit stops runaway chains.
- **Fast.** Replies stream token by token through a thin edge proxy. Each bot's history is replayed byte-for-byte so prompt caching hits every turn. Three modes: Fast (Haiku 5.5), Build (Sonnet 5.5), Deep (Opus 5.5).
- **Always on.** **Run in cloud** hands the goal to Claude Managed Agents. Each bot gets its own computer, the Lead coordinates the team, and you get a push when it's done or needs approval. **Routines** run teams on a schedule.
- **Gets better on its own.** Bots save memories and propose skills as they work. A Coach reviews finished tasks and cleans up every night. You can approve, undo or forget anything in **Learning**, and skill versions that perform worse are rolled back automatically.
- Web search with sources, photos and files (PDF, text, code), and a hands-free voice mode with a different voice for each bot.

## Layout

```
backend/   Cloudflare Worker (TypeScript, @anthropic-ai/sdk): streaming proxy, cloud runs,
           routines, webhooks → feed → push, memory/skills learning loop, D1
ios/
  ForgeCore/   Swift package: streaming, per-bot transcripts, orchestrator (routing, handoffs,
               hop limit), backend client, templates. Tested on macOS and Linux.
  Forge/       SwiftUI app
  project.yml  XcodeGen project
docs/SETUP.md  deploy, pair, webhooks, push, build
```

Setup instructions are in **[docs/SETUP.md](docs/SETUP.md)**.

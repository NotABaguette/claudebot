# Forge

**Forge** is an iPhone app for teams of focused Claude bots that build toward one goal, inspired by the persistent group-chat bot teams of Grok Bot. Everything runs on **your own server**: a VPS, or a Mac at home.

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
- **A real machine per team.** Each team gets its own Linux container on your server, with `/workspace` kept on disk.
  - Bots run commands and edit files right from the chat, and you watch the output stream in.
  - Risky steps wait for your **Allow**: `sudo`, installs, `git push`, deleting folders, anything outside `/workspace`.
  - Open a **terminal** to the same machine from the app. tmux keeps it alive between visits.
  - Open **previews** of servers the bots start.
- **Fast.** Replies stream token by token through your server. Each bot's history is replayed byte-for-byte, so prompt caching hits every turn. Three modes: Fast (Haiku 5.5), Build (Sonnet 5.5), Deep (Opus 5.5).
- **Always on.** A **Background run** hands the goal to the team as Claude Code sessions (the Claude Agent SDK) inside the team's machine:
  - The Lead coordinates teammates as subagents.
  - Bots start one themselves when you ask for long work in chat, and keep talking with you meanwhile.
  - You get a push when it's done or needs approval.
  - **Automations** keep teams working without you:
    - Schedules you set, and follow-ups bots schedule for themselves ("check the deploy in an hour").
    - A **heartbeat** per chat: the bots check in, work through a checklist, and stay quiet when nothing needs doing.
    - **Triggers**: webhook URLs (GitHub or anything else) that start a run when an event arrives.
    - **Standing goals**: an outcome with a metric ("weekly signups above 100"). Every run knows it, a review run measures it with evidence on a schedule and works on what moves it, and you're notified when it's met.
  - Work survives server restarts, queues by priority, and stops at the spend caps you set. One tap stops everything.
- **Loop mode.** Give a goal to a **Master** that drives your bots until it's achieved:
  - The Master writes a checklist that defines "done", then pushes the bots in loops.
  - Each loop it either hands work to the whole team under its Lead or assigns specific bots tasks in parallel.
  - After each loop it reads their reports, checks them against the checklist, and writes sharper directions for the next loop.
  - You can steer it at any time, and you get a push after every loop.
  - It stops when every check passes, or at the loop cap or dollar cap you set (for example 10 loops / $5). You can pause it, or add loops or budget and resume.
- **Gets better on its own.** Memories and skills are folders on your server, and every change is versioned.
  - Bots save memories as they work, and build skills: folders with instructions, scripts and even small tools of their own, checked before they are published ([details](docs/SETUP.md#skills-what-bots-know-how-to-do)).
  - Every night each team holds a practice session over the day's evidence (what you corrected, what failed, which skills helped) and improves its skills, tools and notes, including its own guide to improving ([details](docs/SETUP.md#practice-sessions-how-the-team-improves-itself)).
  - Ready-made skills install from any GitHub repository with `SKILL.md` folders.
  - A Coach reviews finished tasks, learns from your edits to replies and from results marked good or bad (a merged pull request counts), and tidies the memory stores every night.
  - In **Learning** you can approve, undo or forget anything.
  - Skill versions that do worse than the one before are rolled back automatically.
- Web search that runs on your own server (SearXNG to search, Crawl4AI to read pages), with no per-search fees and the same tools in chat and background runs ([details](docs/SETUP.md#web-search)). Also photos and files (PDF, text, code), and a hands-free voice mode with a different voice for each bot.
- Connect any MCP server (GitHub, Linear, Notion, your own) with a sign-in link or a key; bots use its tools in chat and in background runs, keys stay on the server, and every tool is Allow, Ask or Off ([details](docs/SETUP.md#connections-mcp-servers)).
- **Works in any browser.** The server also serves a web app for Mac, Windows and Linux. On the iPhone you can add it to the home screen, with no App Store or developer account. It shares each chat with Telegram ([setup](docs/SETUP.md#use-forge-in-a-browser-any-computer-or-your-iphones-home-screen)).
- **A team architect, not a form.** Say what you need. It designs the layout first (how the work is split, where it is checked, what the team writes down, what runs without you), asks only what would change the design, takes changes in your own words, and can redesign a team from the record of how it has actually worked ([details](docs/SETUP.md#the-team-architect)).
- **Shared team memory plus a notebook for each bot.** A team keeps its working agreement, plan and findings in files every member reads and writes; each bot keeps its own lessons; you can read and correct all of it ([details](docs/SETUP.md#memory-and-state-what-a-team-shares-and-what-each-bot-keeps)).
- **A team that talks like a team.** Write to the team and the Lead answers first, then every teammate has the floor: each speaks when it has something of its own and stays silent when it doesn't, and all of them follow the Lead ([details](docs/SETUP.md#group-chat-rules)).
- **Bots that get on with it.** They answer first and briefly, say where things really stand, decide what can be undone and ask one tap-to-answer question for what can't, stay silent in a team when they have nothing new, and stop when you say stop ([details](docs/SETUP.md#how-the-bots-talk-and-work)).
- **Promises are kept by the server, not by a prompt.** Each chat has a list of open work: every background task goes on it, the bots see it at the start of every turn, and an item closes only when its result has reached you ([details](docs/SETUP.md#open-work-what-a-chat-still-owes-you)). Workers get a brief with a checkable "done", a cap on steps, and one call that stops them all.
- **YOLO mode for a team.** One switch and a team stops asking: no approval prompts, no clarifying questions, it just does the job. Your own block and ask-first rules, the spend caps and Stop everything still hold ([details](docs/SETUP.md#safety-spend-caps-the-queue-the-kill-switch)).
- **Your rules, and an optional reviewer.** Block a command or tool outright, or make it always ask. Turn on Auto review and a separate model call lets through the risky actions your own words asked for, and hands you the rest with its reason ([details](docs/SETUP.md#safety-spend-caps-the-queue-the-kill-switch)).
- **Bots know what their background work is doing.** A finished run's result lands in the conversation, the bot that started it is woken to report and carry on, and it can check, steer or stop its runs ([details](docs/SETUP.md#background-tasks-from-chat)).
- **Your Claude plan first.** Background runs use your Claude plan until its usage runs out, then carry on with the API key until the plan resets.
- **Works from Telegram too.** One Telegram bot speaks for your whole team: chat with one bot privately, or turn a Telegram group into a team chat where each bot answers under its own name. Commands and buttons cover everything the app does: bots, background runs, approvals, schedules, goals and learning. No app needed ([setup](docs/SETUP.md#use-forge-from-telegram)).

**Any model provider.** Claude by default, or any Anthropic- or OpenAI-compatible endpoint (OpenAI, OpenRouter, Groq, a local Ollama…), with your own model for each tier. Claude Code on the team machines can run on your Claude Pro/Max subscription instead of the API ([details and limits](docs/SETUP.md#model-provider-and-claude-subscription)).

**What leaves your server:** only the calls to your model provider, made with your API key. No Cloudflare, no hosted agents, no hosted memory. The API key stays on the server. It is never sent to the phone or put inside the team machines; those get a short-lived run token for a proxy on your server instead.

## Layout

```
server/      Node 22 + TypeScript: API for the app, Claude proxy, team machines (Docker), terminal,
             approvals, background runs (Claude Agent SDK), routines, memory/skills on disk, SQLite
  deploy/    install.sh (VPS), systemd unit, Caddyfile, team machine image
ios/
  ForgeCore/   Swift package: the server's API and records, the live chat reducer (the same as the
               web app's), Markdown rules. Tested on macOS and Linux.
  Forge/       SwiftUI app: a client of the server's chat engine, at parity with the web app
  project.yml  XcodeGen project
docs/SETUP.md  install, pair, push, build, security model
```

Setup instructions are in **[docs/SETUP.md](docs/SETUP.md)**.

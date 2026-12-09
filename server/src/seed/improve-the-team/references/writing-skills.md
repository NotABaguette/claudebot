# Writing a skill

A skill is a folder: `SKILL.md`, plus whatever it points to. `SKILL.md` starts with frontmatter:

```
---
name: the-folder-name
description: What it does and when to use it, in the words a task would use.
---
```

- The description is how a bot decides whether to open the skill, and it is all the bot sees beforehand. Name the situations ("asked to deploy", "a CSV export is needed") instead of summarizing the contents.
- Write what a capable colleague would not already know: this project's commands, the order that matters, the traps. Leave out what anyone would do anyway.
- Give the goal and the limits, not every step. Spell steps out only where their order or completeness matters, and say why it does.
- Keep a Gotchas section and add to it each time something surprises you. It is usually the most useful part of a skill.
- Keep `SKILL.md` short. Put detail in files next to it (`references/api.md`, `examples/report.md`) and say in `SKILL.md` when to read each one.
- A skill that needs facts from the user (a channel, an account name) says which memory file holds them, and to ask once when they are missing.
- A skill's own folder is read-only once published. If it keeps a log or data between uses, keep that in `/workspace/.forge/skill-data/<name>/`.
- If the folder has `check.sh`, it runs when the skill is published and must exit 0. Use it for a quick, real test of the scripts.

Limits: text files only, 64 KB a file, 40 files, and `SKILL.md` itself under 12 KB.

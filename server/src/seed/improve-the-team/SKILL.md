---
name: improve-the-team
description: How this team gets better over time, by turning what happened in real work into better skills, scripts, tools and memory. Use in a practice session, or when a task shows something worth keeping for next time.
---

The team improves by changing what the next run starts with: memory (facts), skills (how to do a kind of task), and scripts and tools (work done by code instead of by you). Nothing else carries over from one run to the next.

## What is worth changing

Work from evidence, the most telling first:

- The user corrected, edited, re-asked or rated something down. Nothing says more; find what would have prevented it.
- A problem a bot reported, or a tool that keeps failing.
- The same steps done by hand in several runs. That is a script or a tool.
- A run that took long or failed for a reason a note would have avoided.
- A skill whose newer version does worse than the one before, or that nobody opens.

A one-off teaches nothing lasting. Leave it.

## Where a lesson belongs

| What you learned | Where it goes |
|---|---|
| A fact about the user, the project or a decision | memory: `/mnt/memory/you/`, the team folder, or your own folder |
| A surprise inside a task that a skill covers | that skill's Gotchas section |
| A procedure that will recur | a skill |
| Steps that are the same every time | a script inside the skill |
| Something every bot should be able to call, bots without a machine included | a tool (a skill with `mcp.json`) |
| Something only the user can fix: a missing credential, a permission, a broken connection | your report, and `mcp__forge__report_problem` if it blocks work |

## Making the change

- A skill: read `references/writing-skills.md`.
- A script or a tool: read `references/building-tools.md`. `assets/mcp_server.py` is a working tool server to start from.
- Build in `/workspace/.forge/skills/<name>/`, try it there, then publish it with `mcp__forge__publish_skill`. To change a skill that exists, copy its folder from the library first and publish under the same name.
- Prefer a small change to a rewrite. The library keeps each version's record, and a version that does worse than the one before it is put back.
- In a chat there is no publishing tool. Propose an instructions-only skill with `propose_skill`, or start a background task to build and publish one that needs scripts or a tool.

## Gotchas

- The skills library is read-only on the machine. Publishing is the only way in.
- A skill that came with an installed pack can't be edited. Publish your own under another name, or keep the lesson in memory.
- When the user reviews skills before they go live, publishing answers "waiting for approval". Your part is done; say in your report what is waiting.
- Keys, tokens and passwords never go in a skill, a script or memory.
- This guide is the team's own. When it is wrong or thin, fix it the same way as any other skill.

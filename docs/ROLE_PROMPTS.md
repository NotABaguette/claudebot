# Role prompts and working principles

The four role prompts are versioned markdown files in `server/src/seed/role-prompts/`: `lead.md`, `worker.md`,
`verifier.md` and `integrity-reviewer.md`. Each one starts with `<!-- forge-role: <role>; version: N -->`.

- **Editing.** `GET /settings/prompts` lists them. `PUT /settings/prompts/:role` with `{ text }` saves an edited
  copy to `DATA_DIR/prompts/<role>.md`; its version is one more than the version it replaces. `DELETE` goes
  back to the shipped file. Every edit and reset is written to the audit log.
- **The safety core.** The server always appends a fixed safety core (`SAFETY_CORE` in
  `server/src/roleprompts.ts`) to each prompt. An edit can't remove it.
- **Where each prompt is used:**
  - Lead: in the chat Lead's system prompt (chatlane.ts) and in a run's Lead prompt (agents.ts).
  - Worker: in teammate agents (agents.ts) and in the brief for a board task's worker (taskboard.ts).
  - Integrity reviewer: in that brief instead, when the task comes from an integrity case.
  - Verifier: in the run started by `POST /chats/:id/tasks/:n/verify`.

## What the code enforces, beyond the prompts

| Principle | Enforcement | Test |
|---|---|---|
| Verify before saying done | A bot can't move a task to done unless its body has a `Verified:` line (taskboard.ts). | principles, taskboard |
| Track work | Done stays done; only a person reopens a task. Moving back to queued needs a wake note. for_review needs 2 to 4 options with one recommended. | principles, taskboard |
| Untrusted content | Web search, page and site reads, and connection tool results reach the model inside `<untrusted source=…>`. A closing tag inside the content is defanged. | principles, mcp, skills |
| A denial is final | The same tool and command is refused without asking again, in the same run (or the same chat for 24 hours). The reviewer can't override a denial. | principles, reviewer |
| Stop means stop | stop-all halts queued and running runs and parks in-progress board tasks as queued with a wake note. It reports the runs, the tasks, and anything still winding down. | principles |

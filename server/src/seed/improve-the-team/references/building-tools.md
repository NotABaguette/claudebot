# Scripts and tools

## A script

Put it in the skill (`scripts/fetch_orders.py`) and say in `SKILL.md` how to call it. Bots run it as it is:

```
python3 /mnt/memory/skills/<name>/scripts/fetch_orders.py --since 7d
```

- Take inputs as arguments, print the result, and exit non-zero on failure with a message that says what to fix.
- Put what surprised you in the docstring. The next reader is another bot.
- No secrets in the file. A script that needs a credential says which one and where it comes from; if it is missing, that is a problem to report, not to work around.

## A tool

A tool is for something any bot should be able to call by name with typed inputs, including bots that have no machine. Add `mcp.json` to the skill:

```
{"command": "python3", "args": ["server.py"]}
```

and a server next to it. `assets/mcp_server.py` in this skill is a complete server with no dependencies: copy it as `server.py` and replace the example tool. Bots see the tools as `mcp__<skill_name>__<tool>` (dashes in the skill's name become underscores).

- The server starts in the skill's folder on the team machine, once per chat, and gets no credentials.
- Its stdout carries the protocol and nothing else. Print debugging to stderr.
- Describe each tool by when to use it. Mark tools that only read with `read_only=True`.
- Return errors that say what to do next.
- Publishing starts the server and asks it for its tools. If that fails you get the error back.
- One general tool with a clear input is usually better than several narrow ones.

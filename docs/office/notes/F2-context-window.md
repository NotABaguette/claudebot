# F2: which window variables the pinned Claude Code harness reads

**Pinned version:** `@anthropic-ai/claude-agent-sdk` 0.3.337 (`server/package.json` `^0.3.337`), native binary `@anthropic-ai/claude-agent-sdk-darwin-arm64/claude` as installed in `server/node_modules`.

**Method.** Static reading only. The minified JavaScript embedded in the binary was searched for each variable name, and the code around each read was followed by hand. The binary was **not** run, against a network model or anything else. Minified names (`Hg`, `dH`, `GIt`, ...) are the ones in this build and will change with the next one.

## Findings

| Variable | What the code does with it | Effect for Forge (Claude tier ids on a gateway) | Confidence |
|---|---|---|---|
| `CLAUDE_CODE_AUTO_COMPACT_WINDOW` | Parsed as tokens (`200000`, `200k`, `1m`). The compaction window becomes `min(model window, value)`; it overrides the `/autocompact` setting. **A value under 100,000 is raised to 100,000** (with a warning: "Set it to a size of at least 100k"). | Works for the Claude ids, which the harness believes have a 1M window. Alone it can't go under 100k. | High |
| `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` | A number in (0, 100]. The compaction threshold becomes `min(floor(E * pct / 100), E - 13000)`, where `E = compaction window - min(model max output, 20000)`. | The only way found to compact below 100k tokens: with the window at 100k, `pct` sets the point directly. | High |
| `CLAUDE_CODE_MAX_CONTEXT_TOKENS` | Used as the model's window only (a) for a model id the harness does **not** recognise, or (b) when `DISABLE_COMPACT` is set. For a model in its catalog (all Claude ids) the catalog window wins. | No effect on the Claude ids Forge sends. Set anyway, for a bot whose model is a raw provider name. | High |
| `CLAUDE_CODE_MAX_OUTPUT_TOKENS` | The default `max_tokens` per request, clamped to the model's upper output limit. | Caps each reply so input plus reply fits. | High |
| `CLAUDE_CODE_BLOCKING_LIMIT_OVERRIDE` | Read in the same compaction code; replaces "model window - 3000" as the level at which the harness refuses to send ("blocked"). | Stops a request that would not fit even after compaction. | Medium (the read is clear; the user-facing behaviour at "blocked" was not traced) |
| `DISABLE_COMPACT`, `DISABLE_AUTO_COMPACT` | Turn compaction off. | Not set. | High |

The pass-through in `agentEnv` (`^(CLAUDE_CODE_|...)`) did not match `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`; Forge now sets all of these explicitly.

## What `agentEnv` sets (gateway path only, not with the Claude subscription)

For the smallest window `W` among the run's bots (`harnessLimits`, from `contextWindow` in `compact.ts`, so the learned window, then `MODEL_CONTEXT_WINDOW[_TIER]`, then the provider's `/models`, then 128k) and reply cap `O = min(MODEL_MAX_OUTPUT_TOKENS or 16000, W / 4)`:

- `CLAUDE_CODE_MAX_CONTEXT_TOKENS = W`, `CLAUDE_CODE_MAX_OUTPUT_TOKENS = O`, `CLAUDE_CODE_BLOCKING_LIMIT_OVERRIDE = W - O`.
- `W >= 100k`: `CLAUDE_CODE_AUTO_COMPACT_WINDOW = W` (the harness then compacts at `W - 20000 - 13000` or earlier).
- `W < 100k`: `CLAUDE_CODE_AUTO_COMPACT_WINDOW = 100000` and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE = floor(100 * 0.85 * (W - O) / 100000)`. For `W = 32768`: `O = 8192`, `pct = 20`, compaction at no more than 20,000 tokens, so a request is at most about 28k.

Nothing is set when the provider is Anthropic itself.

## Not verified

- **No behavioural run.** The plan's acceptance test (a run against the fake gateway L1 with a 32k window never sends a request estimated above 32k tokens) is not done: L1 does not exist yet, and this package was not to run the binary. It belongs in F10 (harness bench), which should also record the harness's own token estimate against the gateway's count.
- The harness estimates tokens itself (bytes per token, plus the last response's `usage`). How close that is to a local tokenizer, for Persian and Arabic in particular, is unknown; the 15% margin may not be enough for dense scripts.
- A second, experiment-gated "precompute" compaction path (`Tro`) returns "no" whenever the window comes from the environment and is under 200k. It sits behind a server-side flag (`tengu_sepia_moth`) and should not matter with non-essential traffic off; the main path (`iqo` -> `Bme` -> `GIt`) does use the threshold above.
- Every finding is for this build only. Re-check after any SDK upgrade (search the binary for the variable names and the "at least 100k" message).

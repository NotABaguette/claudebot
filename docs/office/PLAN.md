# Forge Office: engineering plan for Phase 0 and the pilot

Companion to `DESIGN.md` (same folder). Each work package below is sized for one coding agent. Packages in the same wave have no dependencies on each other and can run in parallel, each in its own git worktree.

## 1. Ground rules for every package

- **Scope.** Touch only the paths listed in the package. Anything else needs a note to the coordinator first.
- **Contracts are frozen after P00.** Schemas and interfaces live in `office/contracts/`. A package that needs a contract change proposes it in `office/contracts/CHANGES.md` and stops until it is accepted, because other packages are building against the same contract in parallel.
- **Tests first.** Every package ships its tests. Python: `cd office/desk && uv run pytest -q`. Review app: `cd office/review && npm test`. Forge: `cd server && npx vitest run test/<file>` and `npm run typecheck`.
- **No network at test time, no cloud ever.** Tests use local containers and the fake model gateway (L1). Nothing may call a hosted model, OCR or SaaS API.
- **Data integrity.** Synthetic fixtures are for unit tests of code only. No accuracy figure, bake-off result or exit criterion may be computed on synthetic data; those run on the company's gold set (I3) and are reported with the gold-set version. If the gold set is not available, say so and stop.
- **No company data in git.** The gold set lives outside the repository at the path in `OFFICE_GOLD_DIR`.
- **Language.** Identifiers, tool names, schemas and prompts in English. Test data must include Persian and Arabic strings, both digit sets, and RTL sheets wherever text or numbers are handled.
- **Done means:** acceptance tests pass, typecheck and lint pass, the package's `README` section states what was built and what was not, and no file outside the package's paths changed.

## 2. Stack and layout

| Part | Choice |
|---|---|
| Desk service | Python 3.12, uv, FastAPI, pydantic v2, SQLAlchemy 2 + Alembic, psycopg 3, pytest, httpx |
| Workbook engine | lxml, zipfile, python-calamine, openpyxl (read-only mode) with defusedxml; LibreOffice headless in a pinned container |
| PDF | pypdfium2, qpdf, Tesseract (`fas`, `ara`, `eng` from tessdata_best) |
| Bot tools | MCP server over Streamable HTTP (official Python SDK) |
| Review app | React 19, Vite, TypeScript, TanStack Query, wouter, AG Grid Community, Vitest, Playwright |
| Database | PostgreSQL 16+ |
| Forge changes | Existing stack in `server/` (Node 22, TypeScript, Vitest) |

New top-level folder in this repository (it can be split into its own repository later; nothing in it imports from `server/`):

```
office/
  contracts/        JSON Schemas, OpenAPI, MCP tool definitions, CHANGES.md
  fixtures/         synthetic workbooks and PDFs for unit tests, with a generator
  desk/             Python package "desk"
    desk/normalize/ desk/xlsx/ desk/pdf/ desk/store/ desk/nc/ desk/llm/
    desk/pipeline/  desk/ledger/ desk/api/ desk/mcp/
    migrations/     tests/     docker/
  review/           React app
  gold/             gold-set format, loader, scorers (no data)
  bench/            harness and bake-off runners
  deploy/           Compose files and Ansible roles for the owner's infrastructure
  dev/              local end-to-end stack (Compose)
```

## 3. Package map

"Mac" means buildable and testable now on a Mac with Docker, using fakes or small local models. "Infra" means it needs the owner's servers, GPUs, Active Directory or people.

| ID | Package | Wave | Depends on | Runs on |
|---|---|---|---|---|
| P00 | Contracts and skeleton | 0 | - | Mac |
| T0 | Synthetic fixture corpus | 0 | - | Mac |
| N1 | Numbers and digits | 1 | P00 | Mac |
| N2 | Dates and calendars | 1 | P00 | Mac |
| N3 | Identifiers, match keys, aliases | 1 | P00 | Mac |
| X1 | Workbook reader and fingerprint | 1 | P00, T0 | Mac |
| X2 | Surgical patcher | 1 | P00, T0 | Mac |
| X3 | Recalculation worker | 1 | P00, T0 | Mac |
| P1 | PDF ingest, text-layer gate, rendering | 1 | P00, T0 | Mac |
| S1 | Database schema and work queue | 1 | P00 | Mac |
| S2 | Evidence store | 1 | P00 | Mac (Object Lock test: Infra) |
| S3 | Audit chain | 1 | P00 | Mac |
| L1 | Model client, fake gateway, one-shot step runner | 1 | P00 | Mac |
| NC1 | Nextcloud client | 1 | P00 | Mac |
| R0 | Review app shell, three languages, RTL | 1 | P00 | Mac |
| G1 | Gold-set format and scorers | 1 | P00 | Mac |
| F1-F9 | Forge changes (nine packages) | 1 | - (F8: P00) | Mac |
| X4 | Cell diff | 2 | X1 | Mac |
| X5 | Post-apply proof | 2 | X1, X2 | Mac |
| X6 | Workbook rules and file card | 2 | X1, N1-N3 | Mac |
| P2 | Reader adapters | 2 | P1, L1 | Mac (real readers: Infra) |
| NC2 | File events, index sync, sweep | 2 | NC1, S1 | Mac |
| F10 | Harness bench | 2 | F1-F4, G1 | Mac (real numbers: Infra) |
| P3 | Extraction, consensus, citations | 3 | P1, P2, N1-N3, L1, S1, S2 | Mac |
| C1 | Change sets: preview, propose, validate, tier | 3 | S1-S3, X2-X6, L1 | Mac |
| K1 | Reconciliation and findings ledger | 3 | S1, N1-N3 | Mac |
| H1 | Human-change capture | 3 | NC2, X4, S3 | Mac |
| C2 | Checker step | 4 | C1, P3 | Mac |
| C3 | Decisions and approvals | 4 | C1 | Mac |
| M1 | MCP server and `desk` command | 4 | C1, P3, NC1 | Mac |
| A1 | Review API, live stream, sign-in | 4 | C1, C3 (contract only), K1 | Mac |
| R1 | Decisions inbox screen | 4 | R0 | Mac |
| R2 | Change review screen | 4 | R0 | Mac |
| R3 | Findings, timeline, AI staff, metrics screens | 4 | R0 | Mac |
| C4 | Apply, re-base, revert | 5 | C1, C3, NC1, X5 | Mac |
| B1 | Forge bridge and notifications | 5 | C1, M1, NC1 | Mac |
| Q1 | Canaries, sampling, programme metrics | 5 | C3, A1 | Mac |
| E1 | Local end-to-end stack and test | 6 | all above | Mac |
| D1 | Deployment roles | 6 | E1 | Mac to write, Infra to run |
| I1-I9 | Infrastructure, gold set, bake-offs, pilot go-live | alongside | see section 10 | Infra |

R1-R3 build against the mock server generated from the OpenAPI contract in R0, so they do not wait for A1.

---

## 4. Wave 0

### P00 Contracts and skeleton
- **Goal.** Fix every shared shape so the other packages can be built in parallel.
- **Outputs.** `office/contracts/`: `ops.schema.json` (`set_cell`, `append_rows`, `add_file`, `move`, `rename`, `tag`), `change_set.schema.json` (id, desk, maker, on-behalf-of, base versions with ETag and SHA-256, ops, evidence refs, states `draft, validating, rejected_by_checks, waiting_approval, approved, applying, applied, stale, reverted, failed`, tier), `citation.schema.json` (document hash, page, box in page points, text as written, normalised value, method, readers agreeing), `extraction.schema.json`, `file_card.schema.json` (layout layer: sheets, roles, header rows, input ranges, check cells, control totals, locale block; table layer: Frictionless Table Schema), `finding.schema.json`, `decision.schema.json`, `event.schema.json` (audit event kinds), `check_result.schema.json`, `openapi.yaml` (Review API), `mcp_tools.json` (names and input schemas: `library_search`, `library_list`, `file_info`, `checkout`, `get_extraction`, `xlsx_inspect`, `preview_change_set`, `propose_change_set`, `change_set_status`, `next_items`, `complete_item`, `open_finding`, `ask_human`, `desk_metrics`). Pydantic models in `office/desk/desk/types.py` and generated TypeScript types in `office/review/src/api/types.ts`. Python and Node project scaffolding, lint and test commands, `office/README.md`.
- **Interfaces.** Python protocol stubs with docstrings, no bodies, in `desk/interfaces.py`: `Normalizer`, `WorkbookReader`, `Patcher`, `Recalculator`, `Differ`, `Prover`, `RuleEngine`, `EvidenceStore`, `AuditLog`, `ModelClient`, `Reader`, `LibraryClient`, `Queue`.
- **Acceptance.** Every schema validates against its meta-schema; one valid and one invalid example per schema under `contracts/examples/` and a test that checks them; pydantic models round-trip the examples; TypeScript types generate without error; `mcp_tools.json` contains no tool that writes, deletes or shares.
- **Dependencies.** None. This package goes first and alone.

### T0 Synthetic fixture corpus
- **Goal.** Small workbooks and PDFs that exercise every structure the engine must preserve or read.
- **Outputs.** `office/fixtures/` with a generator script and the generated files checked in. Workbooks: plain table; table object with formula columns; RTL sheet; Persian and Arabic text; Persian and Arabic-Indic digits stored as text; merged cells; conditional formatting incl. the extended (x14) kind; data validation; defined names; a chart; a pivot table with cache; an image; comments; a `.xlsm` with a macro part; shared strings with rich text; inline strings; dates as serials and as text; error cells; an external link. Structures no library can author are written as raw package parts. PDFs: born-digital English, Persian and Arabic invoices; a PDF with a visual-order (broken) text layer; an image-only scan; a bank-statement table with running balance. Each fixture has a `manifest.json` describing what it contains and the expected values.
- **Acceptance.** Generator is deterministic (same bytes on rerun); manifest lists every feature above; each workbook opens in LibreOffice headless without error (smoke test in a container).
- **Dependencies.** None; runs in parallel with P00.

---

## 5. Wave 1: independent foundations

### N1 Numbers and digits
- **Goal.** Parse amounts as written in the three languages; always keep the original.
- **Paths.** `desk/normalize/numbers.py`, tests.
- **Interface.** `parse_amount(raw: str, field: FieldType, locale_hint) -> Amount{raw, value: Decimal|None, unit, multiplier, flags[]}`; `to_ascii_digits(raw)`.
- **Acceptance.** Table-driven tests: Persian and Arabic-Indic digits; `٬ , ،` as thousands; `٫ .` as decimal; `/` as decimal in Persian amounts, flagged `ambiguous_slash`; parentheses and trailing minus; mixed digit sets flagged; bidi control characters stripped; Rial, Toman (x10, flagged as display unit), AED; header multipliers ("ارقام به میلیون ریال", "in thousands"); never raises on garbage, returns `value=None` with a flag. Property test: `parse(format(x)) == x` for each supported style.

### N2 Dates and calendars
- **Paths.** `desk/normalize/dates.py`, tests.
- **Interface.** `parse_date(raw, calendar_hint) -> DateValue{raw, iso: date|None, calendar: jalali|hijri|gregorian|unknown, flags[]}`; `to_calendar(iso, calendar) -> str`; `month_bounds(calendar, year, month)`.
- **Acceptance.** Jalali by the 33-year rule: 1399, 1403 and 1408 are leap years, 1404 is not; pinned conversion table of at least 50 dates. Hijri by Umm al-Qura with a pinned table; out-of-range years flagged. Month names in Persian, Arabic and English for all three calendars. Gregorian read as day/month/year. Years 1300-1499 without a calendar signal return `unknown` with `ambiguous_calendar`, never a guess. A date more than a year in the future under one calendar is tested under the other and flagged.

### N3 Identifiers, match keys, aliases
- **Paths.** `desk/normalize/ids.py`, `keys.py`, `aliases.py`, tests.
- **Interface.** `validate_iban`, `validate_card`, `validate_ir_national_id`, `validate_trn_format`; `match_key(text, lang) -> str`; `detect_script(text) -> fa|ar|latin|mixed`; `AliasTable.resolve(name) -> counterparty_id|None`.
- **Acceptance.** IBAN mod-97 for UAE (23 characters) and Iranian Sheba (26); Luhn; Iranian national ID check digit; UAE TRN format only. Persian keys map ي to ی and ك to ک, Arabic keys the reverse and fold alef variants; stored values are never altered; ZWNJ kept in display, removed in keys. `looks_identical(a, b)` reports strings that render alike but differ in code points.

### X1 Workbook reader and fingerprint
- **Goal.** One streaming extractor that both the checks and the screens use.
- **Paths.** `desk/xlsx/reader.py`, `fingerprint.py`, tests.
- **Interface.** `read_cells(path, sheets=None) -> Iterator[CellRecord{sheet, ref, formula, value, type, number_format, style_hash, merged_in, has_comment, has_link}]`; `fingerprint(path) -> Fingerprint{part_hashes, per_sheet: {rtl, cells, formulas, errors, merges, cf_ranges, validations, tables}, names, charts, pivots, slicers, comments, has_macros, external_links}`; `inspect(path, sheet, range|None) -> dict` (headers, types, sample rows, formulas in R1C1 form) for the bot tool.
- **Acceptance.** Fingerprint of every T0 workbook matches its manifest; formulas normalised to relative R1C1; values come from python-calamine and agree with the manifest; XML parsing goes through defusedxml and a billion-laughs fixture is rejected; a 200,000-row sheet is read in bounded memory (streaming test); nothing in this module can save a workbook.

### X2 Surgical patcher
- **Goal.** Apply `set_cell` and `append_rows` and change nothing else.
- **Paths.** `desk/xlsx/patcher.py`, tests.
- **Interface.** `apply_ops(src: Path, ops: list[Op], dst: Path) -> PatchReport{touched_parts, cells_written, rows_appended, cached_values_cleared}`; `inject_cached_values(path, values: dict[cellref, value]) -> None`.
- **Behaviour.** Edit only target `<c>` elements in the sheet part; append to shared strings; keep each cell's style index; on `append_rows`, copy the previous row's styles, fill formula columns down in relative form, extend the table `ref` and the sheet dimension; set full recalculation on load; clear cached values of formula cells; copy every other part byte for byte, preserving zip entry order and compression method; refuse an op that targets a formula cell, a merged cell other than its top-left, or a missing sheet.
- **Acceptance.** For every T0 workbook and a scripted set of ops: only the expected parts differ (hash comparison); all other parts are byte-identical; the result opens in LibreOffice headless; `.xlsm` macro part untouched; RTL flag untouched; appended rows inherit formulas and the table grows; refused ops raise typed errors and write nothing.

### X3 Recalculation worker
- **Paths.** `desk/xlsx/recalc.py`, `desk/docker/recalc.Dockerfile` (LibreOffice pinned to one version, 24.8 or later), tests.
- **Interface.** `recalculate(path) -> RecalcResult{values: dict[cellref, value], errors: dict[cellref, code], uncomputed: list[cellref], engine, engine_version}`; a second-engine slot `Recalculator` so Aspose.Cells can be added without changing callers.
- **Behaviour.** Works on a throwaway copy in a container with no network; never returns a saved workbook to callers; timeout and memory limit per job; a pool of warm workers.
- **Acceptance.** Recalculated values of T0 workbooks match the manifest; an edited input changes dependent totals; XLOOKUP, FILTER, LET compute; an unknown function is reported in `uncomputed`, not as a value; a workbook with an external link does not trigger any network attempt; a pathological workbook hits the timeout cleanly.

### P1 PDF ingest, text-layer gate, rendering
- **Paths.** `desk/pdf/ingest.py`, `textlayer.py`, `render.py`, tests.
- **Interface.** `ingest(path) -> PdfDoc{sha256, pages, repaired}`; `page_text(doc, n) -> list[Word{text, box}]`; `gate(doc, n) -> GateResult{trust: bool, reasons[]}`; `render(doc, n, dpi) -> PNG`; `detect_script(page) -> fa|ar|latin|mixed`.
- **Behaviour.** Repair with qpdf; extract with pypdfium2; NFKC then bidi reordering on RTL runs only; gate signals: share of presentation-form characters above 5%, Latin letters dominating a page detected as Arabic-script, reversed words matching a word list better than forward ones, private-use or replacement characters, near-empty text on an image page.
- **Acceptance.** The broken-text-layer fixture is gated out and the clean ones pass; word boxes fall inside the page and overlap the rendered glyphs (checked against fixture manifests); image-only page returns no words and `trust=false`; rendering is deterministic at 300 DPI.

### S1 Database schema and work queue
- **Paths.** `desk/store/models.py`, `desk/migrations/`, `desk/store/queue.py`, tests.
- **Outputs.** Tables: `desks`, `employees`, `files`, `file_versions`, `file_cards`, `extractions`, `extraction_fields`, `change_sets`, `change_ops`, `check_results`, `decisions`, `approvals`, `findings`, `human_changes`, `aliases`, `canaries`, `jobs`. Department is a tenant key on every table with row-level security policies.
- **Interface.** `Queue.enqueue(kind, payload, desk, priority, dedupe_key)`, `claim(worker, kinds) -> Job|None` (`FOR UPDATE SKIP LOCKED`), `complete`, `fail(retry_in)`, `park(until|event)`; decisions that wait days are rows with a status and an `escalate_at` time picked up by a sweeper job.
- **Acceptance.** Migrations apply to an empty PostgreSQL and roll back; two workers never claim the same job (concurrency test); dedupe key prevents double enqueue; a parked job resumes on its event; row-level security blocks a session of desk A from reading desk B; a killed worker's job is reclaimed after its lease.

### S2 Evidence store
- **Paths.** `desk/store/evidence.py`, tests.
- **Interface.** `EvidenceStore.put(bytes|path, kind) -> sha256`, `get(sha256)`, `exists`, `stat`; content-addressed; never overwrites, never deletes.
- **Backends.** `FsEvidenceStore` (write-once directory tree, files made read-only) for the pilot; `S3EvidenceStore` (versioned bucket, optional Object Lock retention) for Ceph RGW.
- **Acceptance.** Same content twice gives one object; a second `put` of different bytes under a forged hash is refused; S3 backend passes the same test suite against a local S3-compatible test server; Object Lock behaviour is covered by a test marked `infra` that runs against Ceph in I2.

### S3 Audit chain
- **Paths.** `desk/store/audit.py`, migration, tests.
- **Interface.** `AuditLog.append(event) -> seq`; `verify(from_seq, to_seq) -> VerifyReport`; `checkpoint() -> Checkpoint{seq, root_hash, signature}`.
- **Behaviour.** Insert-only database role; triggers reject `UPDATE` and `DELETE`; each row stores the previous row's hash; serialised appends; checkpoint signs the chain head with a service key read from a file path (key management belongs to IT); checkpoints are written to the evidence store.
- **Acceptance.** `verify` passes on an untouched log and names the first bad row after a row is altered by a superuser in a test; update and delete fail for the service role; 20 concurrent appenders produce an unbroken chain; a checkpoint verifies with the public key.

### L1 Model client, fake gateway, one-shot step runner
- **Paths.** `desk/llm/client.py`, `steps.py`, `fake_gateway.py`, tests.
- **Interface.** `ModelClient.json(alias, system, user, schema, images=None) -> dict` (OpenAI-compatible chat completions with `response_format` JSON schema, temperature 0, no tools); `run_step(step: StepSpec, inputs) -> StepResult{output, model, tokens_in, tokens_out, attempts}` with validation against the schema and one retry, then escalation to the next alias in the step's ladder; every call tagged with desk, step and item for usage logs.
- **Fake.** A small HTTP server that speaks the same API, returns scripted answers keyed by step and input hash, and can be told to return invalid JSON, time out or disagree, for tests of the guardrails. It also serves `/v1/messages` for Forge tests.
- **Acceptance.** Schema-invalid output is retried once then escalated; escalation order `fast` then `build` then "needs a person"; no silent downgrade from `build` to `fast`; token counts recorded; the client refuses any base URL that is not on a configured allowlist of internal hosts.

### NC1 Nextcloud client
- **Paths.** `desk/nc/client.py`, tests, `office/dev/nextcloud/` (Compose service for tests).
- **Interface.** `LibraryClient.stat(path) -> {file_id, etag, size, mtime, locked_by}`, `list`, `download(path) -> bytes`, `versions(file_id)`, `upload(path, bytes, if_match_etag)`, `lock(path) -> token`, `unlock`, `set_version_label`, `notify(user, subject, link)`, `move`, `tag`; separate credential objects for read-only employee accounts and the applier account.
- **Acceptance (against a Nextcloud container).** `upload` with a stale ETag fails with a typed conflict; a file locked by another account returns a typed "locked" error; lock, write, unlock produces exactly one new version; a read-only account cannot upload into a team folder with a deny ACL; notification appears for the target user. Record in the package README which Nextcloud apps and versions the tests used.

### R0 Review app shell, three languages, RTL
- **Paths.** `office/review/` (scaffold, routing, layout, auth stub, API client, mock server from `openapi.yaml`, i18n).
- **Outputs.** App shell with navigation (Decisions, Changes, Findings, Activity, AI staff), English, Persian and Arabic UI strings, full layout mirroring for RTL, bundled Persian/Arabic font and a Latin font, `dir="auto"` on all content cells, shared components: `Amount` (as written + parsed), `DateValue` (source calendar + ISO), `PageRegion` (server-rendered page image with positioned highlight boxes), `LiveStream` hook (server-sent events).
- **Acceptance.** Playwright: language switch flips layout direction; a Persian sheet name and an English file name render correctly in one row; `PageRegion` draws a box at the right place for a fixture page at two zoom levels; no request leaves the app's origin (fonts and scripts are bundled); mock server serves every route in the OpenAPI file.

### G1 Gold-set format and scorers
- **Paths.** `office/gold/` (format spec, loader, scorers, annotation helper), tests.
- **Outputs.** Directory format under `OFFICE_GOLD_DIR`: `pages/<id>.{pdf,png}` with `<id>.fields.json` (two independent keyings plus the adjudicated answer), `tasks/<id>/{before.xlsx, instruction.md, expected.json}`, `fidelity/<name>.xlsx`, `VERSION`. Scorers: field exact match after normalisation by field type; per-language and per-document-type breakdown; workbook task pass only if every target cell matches and no other cell changed; tool-call validity; a small command-line helper for annotators that shows a page and records keyed fields, and reports disagreements between the two keyings.
- **Acceptance.** Scorers are tested on a tiny synthetic set with known scores; a report always prints the gold-set version and counts; the loader refuses to run if `OFFICE_GOLD_DIR` is inside the repository.

### Forge changes (run in parallel; all under `/Users/kiarashrzg/Documents/claudebot/server/`)

**F1 Allow a private MCP address.**
- **Why.** `src/mcphub.ts` refuses private addresses; `allowPrivate` (line 88) can only be set by tests through `setMcpTestOptions`, so an on-prem Desk MCP server cannot be connected.
- **Change.** Add `FORGE_ALLOW_PRIVATE_MCP` to `src/env.ts` and use it in `checkUrl` (line 186) and the second `checkPublicUrl` call (line 732), mirroring `FORGE_ALLOW_PRIVATE_PROVIDER` and `checkProviderUrl` in `src/gateway.ts`. Document in `docs/SETUP.md`.
- **Acceptance (`test/mcp.test.ts`).** Without the flag a `10.x` address is refused with a message naming the flag; with it the connection is added and `proxyMcp` reaches it; link-local and cloud-metadata addresses stay refused; public https behaviour unchanged.

**F2 Tell the harness and the chat lane the real context window.**
- **Why.** `KNOWN_WINDOWS` in `src/gateway.ts` (line 73) answers 1,000,000 for the Claude tier ids even when they map to a local model, and `agentEnv` in `src/agents.ts` (line 532) passes nothing about the window, so runs overrun a local model's context.
- **Change.** New settings `MODEL_CONTEXT_WINDOW` and optional per-tier overrides. `listedWindow` skips `KNOWN_WINDOWS` when the provider is not the official Anthropic host and prefers the setting, then the provider's `/models` entry. `agentEnv` sets the harness's window, compaction and output-limit variables explicitly (candidates present in the pinned binary: `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`, `CLAUDE_CODE_MAX_OUTPUT_TOKENS`; the pass-through pattern on line 537 does not match the third).
- **First task.** Their meaning is unverified. Establish by experiment against the fake gateway (L1) which variable actually makes the pinned SDK version compact before the limit, and record the result in the package README.
- **Acceptance.** Unit tests for `listedWindow` and `agentEnv`; a behavioural test in which a run against the fake gateway with a 32k window never sends a request estimated above 32k tokens.

**F3 Harden the Anthropic-compatible path.**
- **Why.** For a non-official host `callProvider` (`src/gateway.ts`, lines 132-156) removes only `fallbacks` and `thinking.block_binding`; structured-output requests and token counting may be rejected or ignored by a local server.
- **Change.** If a request with `output_config.format` gets 400, 404 or 422, retry without it and apply `jsonOnly` to text blocks, as the OpenAI branch already does (lines 165-176). If `count_tokens` returns 404 or 405, answer with the estimator from F4. Send a stable `x-forge-session` header (chat or run id, from `src/runproxy.ts` `forwardModelCall` and the chat lane) so the gateway can keep a session on one replica.
- **Acceptance (`test/gateway.test.ts`).** Each fallback is exercised against a stub; the official-host path is byte-for-byte unchanged; the session header is present on harness and chat-lane calls and absent for the official host.

**F4 Harden the OpenAI translation.**
- **Why.** In `src/openai.ts`, `parseArgs` (line 123) turns invalid tool arguments into `{}`; `fromChatStream` (line 158) reads only `delta.content` and `delta.tool_calls`; `toolResultText` (line 28) turns images into the text "[image]"; `count_tokens` in `src/gateway.ts` (line 181) estimates characters / 4.
- **Change.** Send `strict: true` on tool definitions so the server constrains arguments; on invalid JSON return an input that fails schema validation and carries the raw text, never an empty object; drop `reasoning_content` deltas and strip `<think>` spans from streamed text; count tokens through the provider's tokenize endpoint when it exists, otherwise a script-aware estimate (non-Latin text counted more densely); optional setting `MODEL_VISION_TIERS` that hoists images from tool results into a following user message for the listed tiers.
- **Acceptance (`test/gateway.test.ts`).** Tests for each item, including a Persian paragraph whose estimate is at least twice the old one, a streamed reply with a think span split across chunks, and an invalid-arguments reply.

**F5 Steer bots off files they cannot read.**
- **Change.** In `canUseTool` (`src/agents.ts`), deny `Read` on image, PDF and workbook files when the bot's tier is not in `MODEL_VISION_TIERS` (workbooks always), with a message naming the Desk tools `get_extraction` and `xlsx_inspect`.
- **Acceptance.** Policy tests for each file type and tier; no change for other paths.

**F6 Per-team compute budget.**
- **Why.** `src/meter.ts` has only global hourly and daily limits; the `spend` table already carries `chat_id`.
- **Change.** Optional daily limit per team stored on the team record; checked where runs start and where routines tick; exposed in the team settings API and screen.
- **Acceptance.** A team over its limit cannot start a run and says why; other teams are unaffected; global limits and the kill switch still apply; `test/governance.test.ts` extended.

**F7 Desk team preset.**
- **Change.** In `src/architect.ts`, a preset `Design` that needs no model call: Desk Manager (lead, build tier), Intake Clerk, Bookkeeper, Reconciler, Archivist; `talk: "lead"`; charter text describing the desk rules from `DESIGN.md` sections 4 and 6; heartbeat off. Offer it in the team builder.
- **Acceptance.** Creating a team from the preset makes five bots with the right tiers and settings without any model call (`test/blueprint.test.ts` or `test/builder.test.ts`).

**F8 Desk skill.**
- **Change.** `src/seed/desk-files/`: `SKILL.md` (when to use each Desk tool; inspect before proposing; declare target ranges; every value needs a citation; never write workbooks; what to do on a rejected change set) and scripts: `desk` command (`desk fetch <checkout-id>` downloads a read-only copy into `/workspace/in`; `desk inspect <file>`), plus pandas matching helpers. Seeded through `seedSkills` in `src/improve.ts`.
- **Interfaces.** Tool names and schemas from `office/contracts/mcp_tools.json`.
- **Acceptance (`test/skills.test.ts`).** The skill is seeded read-only; `desk fetch` against the fake Desk endpoint writes a read-only file and refuses a path outside `/workspace/in`.

**F9 Data libraries in the team image.**
- **Change.** `deploy/workspace.Dockerfile`: bake in pandas, openpyxl, python-calamine, defusedxml and lxml; build arguments for an internal apt mirror and Python package index.
- **Acceptance.** A built image imports all five; the build succeeds with the index pointed at a local mirror container (`test/docker.test.ts` pattern).

---

## 6. Wave 2

### X4 Cell diff
- **Paths.** `desk/xlsx/diff.py`, tests. Depends on X1.
- **Interface.** `diff(before, after, recalc_before=None, recalc_after=None) -> Diff{direct: [CellChange], ripple: [CellChange], format_only, added, removed, parts_changed, lookalikes}`; each change classified `formula_changed | input_changed | value_changed_by_recalc | format_only | added | removed`.
- **Acceptance.** Ops applied by X2 appear as `direct`, moved totals as `ripple`; a ي/ی swap and digits-as-text are reported as `lookalikes`; chart or pivot part changes appear in `parts_changed`; keyed tables align by key when the file card declares one.

### X5 Post-apply proof
- **Paths.** `desk/xlsx/proof.py`, tests. Depends on X1, X2.
- **Interface.** `prove(before, after, ops) -> Proof{ok, violations[]}`.
- **Acceptance.** Passes for every X2 result; fails, naming the violation, when a test tampers with: an extra cell, a formula text, a style index, an untouched part, a count in the fingerprint. A mutation test changes one random byte in a random untouched part 200 times and the proof catches all of them.

### X6 Workbook rules and file card
- **Paths.** `desk/xlsx/rules.py`, `filecard.py`, tests. Depends on X1, N1-N3.
- **Interface.** `check_rules(before, after, diff, card) -> list[RuleResult{rule: R1..R9, ok, cells, message}]`; `validate_ops(ops, card) -> list[OpIssue]` (types, calendar validity, duplicate key, magnitude sanity, control totals after recalculation); `draft_card(workbook) -> FileCard` (profiling a legacy workbook into a draft a person confirms).
- **Acceptance.** One failing fixture per rule R1-R9, including a new `=IMAGE("http://...")` and a formula replaced by a constant; Rial/Toman factor-of-10 flagged; a control total that no longer holds blocks; `draft_card` finds header rows, column types and formula columns on T0 tables.

### P2 Reader adapters
- **Paths.** `desk/pdf/readers/` (`paddle_vl.py`, `qwen_vl.py`, `tesseract.py`), tests. Depends on P1, L1.
- **Interface.** `Reader.read_page(image, lang_hint) -> PageRead{words: [Word{text, box, conf}], tables: [...]}`; `Reader.read_fields(image, schema) -> dict` for the vision-language reader; `Reader.read_crop(image) -> str` for tie-breaks.
- **Acceptance.** Tesseract adapter reads the T0 scans (Persian, Arabic, English) with boxes; the two model-backed adapters are tested against the fake gateway with recorded response shapes and handle malformed output; each adapter reports engine name and version. Real accuracy is measured only in I5.

### NC2 File events, index sync, sweep
- **Paths.** `desk/nc/events.py`, `desk/pipeline/index.py`, tests. Depends on NC1, S1.
- **Behaviour.** Webhook receiver that checks a shared-secret header, de-duplicates, and enqueues by file id; an index of files and versions per desk; a sweep every 10 minutes that walks team folders by ETag and repairs anything a webhook missed; folder rules (`Inbox`, `Documents/<year>/<month>`, `Books`, `Reports`, `Archive`) with the desk's calendar for year and month.
- **Acceptance (against the Nextcloud container).** Upload, modify, move and delete are reflected in the index through the webhook and, with webhooks disabled, through the sweep; a forged webhook is rejected; duplicates enqueue once.

### F10 Harness bench
- **Paths.** `office/bench/harness/`. Depends on F1-F4, G1.
- **Goal.** One command that runs a list of tasks through a Forge instance on a chosen provider path and model, and reports schema-valid tool-call rate, runs free of harness failure, turns, tokens in and out per task, prefix-reuse rate where the gateway reports it, and wall time.
- **Acceptance.** Runs end to end on a Mac against the fake gateway on both provider paths (plumbing only) and optionally against a small local model; output is a JSON file plus a table; it refuses to print accuracy unless tasks come from the gold set. Real figures come from I6.

---

## 7. Wave 3

### P3 Extraction, consensus, citations
- **Paths.** `desk/pipeline/extract.py`, `desk/pdf/consensus.py`, tests. Depends on P1, P2, N1-N3, L1, S1, S2.
- **Behaviour.** Per document: classify type (one-shot step on `fast`); per page take trusted text or run readers A and B; normalise; accept a field only when two independent readers agree and the document's arithmetic and checksums hold; otherwise re-read the crop with reader C; still unresolved fields become `disputed` with the crop stored. Every value is stored raw, normalised and parsed with page, box, readers and versions. Extraction is cached by file hash. Document types in the pilot: invoice, bank statement, generic letter.
- **Acceptance.** With scripted readers: agreement accepts; disagreement resolved by C; three-way disagreement produces a disputed field and a decision; an invoice whose lines do not sum is flagged; bilingual fields that disagree are flagged; re-running on the same hash makes no model call; every accepted field has a citation that validates against the contract.

### C1 Change sets: preview, propose, validate, tier
- **Paths.** `desk/pipeline/changeset.py`, `tier.py`, tests. Depends on S1-S3, X2-X6, L1.
- **Interface.** `preview(desk, employee, ops, base_versions) -> Preview{diff, rule_results, issues}` (nothing stored); `propose(...) -> change_set_id`; `validate(change_set_id)` runs fingerprint, patch on a copy, proof, recalculation, rules, file-card checks and evidence checks, stores pre-images and the proposed file in the evidence store, and writes check results; `assign_tier(change_set) -> T0..T3` from configurable inputs (amount, change type, period status, bulk size, check results, checker verdict).
- **Acceptance.** A valid proposal reaches `waiting_approval` with a stored diff; each kind of failure (missing citation, op outside input range, proof violation, new error value, broken control total) reaches `rejected_by_checks` with machine-readable reasons a bot can act on; a bounded number of resubmissions per item, then a decision for a person; tier table tests incl. "any checker disagreement is T3"; multi-file change sets validate all files or none; every state change appends an audit event.

### K1 Reconciliation and findings ledger
- **Paths.** `desk/ledger/`, tests. Depends on S1, N1-N3.
- **Behaviour.** Declared checks per desk with a schedule; pilot check kind: document to book (every filed invoice has a matching row; amount, date, counterparty agree). Prioritised match rules, each with an id: exact, then tolerance, then one-to-many. Findings with a stable key so a rerun updates the same row and a finding that no longer reproduces closes itself. Ages 0-30, 31-60, 61-90, over 90 days. Export of the ledger as a workbook.
- **Acceptance.** Table-driven matching tests incl. Persian and Arabic counterparty aliases and mixed calendars; rerun idempotence; self-closing; export opens and matches the table.

### H1 Human-change capture
- **Paths.** `desk/pipeline/human_changes.py`, tests. Depends on NC2, X4, S3.
- **Behaviour.** On a file-written event by a person on a registered book, diff against the previous version and record a human change with the cell diff; mark waiting change sets on that file for re-basing.
- **Acceptance.** An edit made through WebDAV as a user account produces one human-change record with the right cells and an audit event; an edit by the applier account does not.

---

## 8. Wave 4

### C2 Checker step
- **Paths.** `desk/pipeline/checker.py`, tests. Depends on C1, P3.
- **Behaviour.** One-shot step that receives the source evidence (page crops, extracted fields) and the proposed diff, never the maker's reasoning, and returns a verdict per value under a schema (`agree | disagree | cannot_tell` plus the value it reads). The server picks the alias so that the checker's model family differs from the maker's: `check` normally, the GLM pool when the maker was a Qwen model. Families are configuration, recorded on the result.
- **Acceptance.** The request sent to the model contains no maker text (asserted on the fake gateway's log); same-family configuration is refused at start-up; a disagreement raises the tier to T3; `cannot_tell` raises to at least T2.

### C3 Decisions and approvals
- **Paths.** `desk/pipeline/decisions.py`, tests. Depends on C1.
- **Behaviour.** Decision kinds: change approval, disputed reading, finding ruling, file-card confirmation, filing ambiguity, question from an AI employee (`ask_human` parks the item; the answer re-queues it). Routing to the approver group of the folder; delegation; escalation at `escalate_at`; decisions never expire silently. Rules enforced on the server: approver is not the maker and not the on-behalf-of user; T3 needs two distinct approvers and a typed key figure that must equal the proposed value; per-cell accept or reject produces a narrowed change set that is re-validated.
- **Acceptance.** Each rule has a test that tries to break it through the API; escalation fires; partial approval re-validates; all actions append audit events.

### M1 MCP server and `desk` command
- **Paths.** `desk/mcp/server.py`, `desk/api/checkout.py`, tests. Depends on C1, P3, NC1.
- **Behaviour.** Streamable HTTP MCP server exposing exactly the tools in `mcp_tools.json`. Each employee authenticates with its own bearer token (one Forge Connection per employee, scoped to that bot), which maps to its read-only library account; rate limits per employee (default 50 proposals per 10 minutes); `checkout` records ETag and hash and returns a one-time download id for the `desk fetch` command; `xlsx_inspect` and `get_extraction` return structured data; `desk_metrics` returns the desk's goal numbers with evidence text.
- **Acceptance.** Tool list equals the contract; an employee cannot see files outside its folders; a stop flag per employee blocks proposals; the one-time download id works once; Forge's hub can list and call the tools through `/mcp/<id>` with F1 enabled (integration test with a Forge dev server).

### A1 Review API, live stream, sign-in
- **Paths.** `desk/api/`, tests. Depends on C1, K1, and the C3 contract.
- **Behaviour.** FastAPI implementation of `openapi.yaml`; OpenID Connect sign-in against Keycloak; AD groups from the token decide which desks and decisions a person sees; server-sent events for change-set states and AI staff activity; page images and crops served from the evidence store with authorisation; deep links for notifications.
- **Acceptance.** Contract tests generated from `openapi.yaml`; a user of desk A gets 404 on desk B objects; the event stream replays from a cursor after reconnect; sign-in works against the Keycloak container in `office/dev`.

### R1 Decisions inbox screen
- **Paths.** `office/review/src/screens/Decisions/`. Depends on R0.
- **Behaviour.** "Waiting for you" list ranked by tier and amount; kinds as in C3; "AI staff now" panel fed by the live stream; delegation; batch review for T1.
- **Acceptance (Playwright against the mock server).** The list updates live; keyboard-only approval path; all three languages; an approver cannot see an approve control on an item they made.

### R2 Change review screen
- **Paths.** `office/review/src/screens/Change/`. Depends on R0.
- **Behaviour.** Three panes: change list with the bot's stated plan, check results and checker verdict; AG Grid diff table (sheet, cell, old and new formula, old and new value, format changes, totals that moved; raw and normalised forms; mirrored for RTL sheets) with a small context strip showing the changed rows with header and neighbours; evidence pane with the page image and highlighted region, value as written, readers that agreed. Per-cell accept or reject; "Open in ONLYOFFICE (read-only)" for current and proposed versions; T3 typed confirmation; lookalike changes marked.
- **Acceptance.** Clicking a diff row highlights the right page region; RTL sheet renders mirrored; typed confirmation blocks until it matches; 5,000 diff rows scroll smoothly.

### R3 Findings, timeline, AI staff, metrics screens
- **Paths.** `office/review/src/screens/{Findings,Activity,Staff,Metrics}/`. Depends on R0.
- **Behaviour.** Findings grouped by check with split view (document region and cell) and actions (fix book, document is wrong, accept as is, not a problem and remember, ask the employee, export); file timeline with revert on applied change sets; per-employee status, counts, approval rate, compute used, link to the Forge run; programme metrics page.
- **Acceptance.** Playwright flows for each action against the mock server in three languages.

---

## 9. Waves 5 and 6

### C4 Apply, re-base, revert
- **Paths.** `desk/pipeline/apply.py`, tests. Depends on C1, C3, NC1, X5.
- **Behaviour.** Before applying: check the employee stop flag, the desk kill flag and rate limits (default 50 writes per 10 minutes); read lock state and editor sessions. Idle and unchanged: lock, upload with `If-Match` as the applier account, verify hash, inject refreshed cached values, run the proof against the stored pre-image, set the version label to the employee and change-set id, unlock. Locked or open in an editor: wait and notify the person, never force. ETag changed: re-base ops whose target cells are untouched and re-validate; otherwise mark `stale` and return to the maker or raise a decision. Multi-file: lock all, abort if any moved, compensating restore on failure, all recorded. Revert creates a new change set restoring pre-images and goes through approval. A recovery routine resolves change sets found in `applying` after a crash.
- **Acceptance (against the Nextcloud container).** Happy path produces one new version per file and a passing proof; a concurrent human edit between approval and apply leads to re-base or `stale`, never an overwrite; a held lock leads to waiting and a notification; a crash injected between two files of a multi-file apply is recovered to a consistent state; revert restores byte-identical pre-images; proof failure restores the pre-image and raises an incident.

### B1 Forge bridge and notifications
- **Paths.** `desk/pipeline/bridge.py`, tests. Depends on C1, M1, NC1.
- **Behaviour.** When items need an agent, post one batched event per desk to its Forge trigger (secret header, idempotency key; `deliver` in `server/src/triggers.ts` limits bodies to 256 KB and events to at most 120 an hour); bots pull items with `next_items`. Fire schedule-like triggers at Jalali and Hijri month boundaries. Send Nextcloud notifications with deep links for decisions and for "changes are waiting for this file".
- **Acceptance.** 500 queued items produce a bounded number of trigger calls; duplicate deliveries are ignored by Forge (integration test with a Forge dev server); month-boundary trigger fires on the right Gregorian day for Jalali and Hijri desks.

### Q1 Canaries, sampling, programme metrics
- **Paths.** `desk/pipeline/quality.py`, tests. Depends on C3, A1.
- **Behaviour.** Plant deliberately wrong change sets (1-2% of an approver's queue, never applied whatever the answer) and record the catch; sample 2-5% of auto-applied T0 and T1 work for human re-performance, 100% of T1 after any model or prompt change; metrics: straight-through rate, override rate, where errors were caught, canary catch rate, approval time median and 95th percentile with the share under a few seconds, checker disagreement rate, unreconciled ageing, tokens and GPU-seconds per task.
- **Acceptance.** An approved canary is never applied and is recorded as a miss; sampling rates hold over 10,000 simulated items; metrics match a hand-computed fixture.

### E1 Local end-to-end stack and test
- **Paths.** `office/dev/` (Compose: PostgreSQL, Nextcloud, ONLYOFFICE Community, Keycloak, fake gateway, Desk API and workers, Review app, a Forge dev server).
- **Acceptance.** One scripted scenario passes on a Mac: a fixture invoice is uploaded to `Inbox`; it is filed and extracted; a scripted bot run proposes an appended row with citations; validation and the checker pass; a test user approves in the Review app (Playwright); the book gets a new version; the proof passes; the audit chain verifies; a second scenario with a human edit in between ends in a re-base. This proves plumbing only; it says nothing about accuracy.

### D1 Deployment roles
- **Paths.** `office/deploy/` (Compose files and Ansible roles: Desk service, Review app, vLLM pools, LiteLLM, Nextcloud with at least four webhook workers, ONLYOFFICE as its own service, Keycloak, PostgreSQL, Redis, monitoring exporters; variables for internal registries and mirrors).
- **Acceptance.** Roles are idempotent in a local VM test; no role pulls from a public registry when the mirror variables are set; a written runbook for first install, upgrade, backup and restore.

---

## 10. Infrastructure, gold set and bake-offs (owner's infrastructure and people)

These run alongside the waves. Each produces a short written result with the gold-set version it used.

| ID | Package | Needs | Output and exit test |
|---|---|---|---|
| I1 | GPU node bring-up | DL380a Gen12 with 8 x RTX PRO 6000; D1 roles | vLLM pools for brain, fast, checker, readers, embeddings; LiteLLM aliases `fast, build, deep, check, vlm, embed, rerank`; `/models` reports the context length; throughput per pool measured; no outbound route from the node |
| I2 | Platform bring-up | VMs, NAS export, AD | Nextcloud, ONLYOFFICE, Keycloak federated with AD, PostgreSQL, Redis, webhook workers, ClamAV, internal mirrors (images, Python, npm, apt, model weights); pilot team folder with ACLs; AI accounts (read-only) and the applier account; S2's Object Lock test when Ceph exists |
| I3 | Gold set v1 | Process owner, two Persian/Arabic annotators, G1 | 200-300 pages keyed twice and adjudicated; 200+ workbook tasks; 30+ fidelity workbooks; signed off by the process owner |
| I4 | Editor test | I2, I3 fidelity corpus | ONLYOFFICE against Collabora on pivots, charts, conditional formats, validation, RTL sheets, both digit sets, Jalali and Hijri dates; Euro-Office smoke test; written choice |
| I5 | Reader bake-off | I1, I3, P2, P3 | Exact match on numbers and dates per language and document type for each reader and for the consensus; pages per GPU-hour; chosen readers and Qwen3-VL size |
| I6 | Brain model and harness test | I1, I3, F1-F4, F10 | GLM-5.3-Flash against DeepSeek V4.1 Flash, on the Anthropic-compatible and OpenAI paths; pass if at least 98% of tool calls are schema-valid and at least 90% of runs finish without harness failure; tokens per task and prefix-reuse rate recorded. If no path passes, start the contingent package F11 |
| I7 | Patcher fidelity and second engine | I3, X1-X5, X3 | Patcher and proof on every fidelity workbook; each result opened in desktop Excel without a repair prompt; LibreOffice against Aspose.Cells disagreement rate; decision to buy Aspose |
| I8 | Pilot go-live | Everything above; F6-F9; pilot department | One Forge instance; desk team from the preset; one Connection per employee; trigger, daily reconciliation schedule, two standing goals; file cards for the pilot books confirmed by the process owner; approvers trained; all book changes T2 or T3 |
| I9 | Backup, restore, monitoring | I2 | NAS snapshots and replication; PostgreSQL point-in-time recovery; Forge data directory nightly; a restore test with hash comparison; dashboards and alerts for queue age, GPU use, proof failures, audit verification |

**Contingent package F11 (only if I6 fails on both paths).** Extend Forge's own chat loop (`runTurn` in `server/src/chatlane.ts`) to run background work with the Desk tool set, and rerun I6 on it.

**Deferred to Phase 2, listed so nobody builds them early.** Operator sign-in for Forge (`server/src/websession.ts`); Talk bridge (`server/src/lanehub.ts`, pattern in `server/src/telegram.ts`); a container-runtime setting for stronger isolation (`server/src/machine.ts`, the `docker run` arguments at line 286); Ceph RGW; signed checkpoints copied to locked storage; keyword and semantic search; Superset; high availability; book-to-book and bank-statement checks; Nextcloud sidebar tab.

## 11. Order of work and critical path

1. **Day 1.** P00 and T0. In parallel, non-code: place the GPU order after configurator confirmation (I1), start I2 and I3. The gold set and the hardware are the long poles; nothing model-dependent can be decided before both exist.
2. **Wave 1.** About 23 agents in parallel: N1-N3, X1-X3, P1, S1-S3, L1, NC1, R0, G1, F1-F9.
3. **Waves 2-4.** As the map shows. The critical path for the product is X1 and X2, then X5 and X6, then C1, then C3, then C4, then E1.
4. **When the GPU node arrives.** I1, then I5, I6 and I7 on the gold set. Their results fix the readers, the brain model, the provider path and the Aspose purchase.
5. **Pilot go-live (I8)** needs E1 green, I4-I7 decided, I9 done.

**What can be finished on a Mac before any server exists:** all of waves 0-6 except running D1. **What cannot:** every accuracy number, model choice, reader choice, editor choice, throughput figure and the harness verdict.

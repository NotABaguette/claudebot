# Forge Office: engineering plan for stage 0 and the first rollout

Revision 3, 12 December 2026. Companion to `DESIGN.md` (same folder). Each work package is sized for one coding agent. Packages in the same wave do not depend on each other and can run in parallel, each in its own git worktree.

## 1. Ground rules for every package

- **Scope.** Touch only the paths listed in the package. Anything else needs a note to the coordinator first.
- **Contracts are frozen after P00.** Schemas and interfaces live in `office/contracts/`. A package that needs a contract change proposes it in `office/contracts/CHANGES.md` and stops until it is accepted.
- **Tests first.** Python: `cd office/desk && uv run pytest -q`. Desk app: `cd office/review && npm test`. Forge: `cd server && npx vitest run test/<file>` and `npm run typecheck`.
- **No network at test time, no cloud ever.** Tests use local containers and the fake model gateway (L1).
- **Data integrity.** There is no owner-supplied test set. Synthetic fixtures test code. No figure computed on synthetic data may be reported as accuracy on the company's files; accuracy comes only from production measurements (packages V1-V3, Q1). Reports must say which kind of figure they show.
- **No company data in git.** Captured production examples live in the Desk database and evidence store only.
- **Language.** Identifiers, tool names, schemas and prompts in English. Test data must include Persian and Arabic strings, both digit sets, and RTL sheets wherever text or numbers are handled.
- **Commercial libraries.** Aspose.Cells and ABBYY FineReader Engine sit behind interfaces. Tests that need them are marked `aspose` or `abbyy` and are skipped when the library or licence is absent; everything else must pass without them.
- **Done means:** acceptance tests pass, typecheck and lint pass, the package's `README` section states what was built and what was not, and no file outside the package's paths changed.

## 2. Stack and layout

| Part | Choice |
|---|---|
| Desk service | Python 3.12, uv, FastAPI, pydantic v2, SQLAlchemy 2 + Alembic, psycopg 3, pytest, httpx |
| Workbook engine and model | lxml, zipfile, python-calamine, openpyxl (read-only mode and its formula tokenizer) with defusedxml; LibreOffice headless in a pinned container; Aspose.Cells in a container |
| PDF | pypdfium2, qpdf, Tesseract (`fas`, `ara`, `eng`), ABBYY FineReader Engine adapter |
| Bot tools | MCP server over Streamable HTTP (official Python SDK) |
| Desk app | React 19, Vite, TypeScript, TanStack Query, wouter, AG Grid Community, Vitest, Playwright |
| Database | PostgreSQL 16+ |
| Forge changes | Existing stack in `server/` (Node 22, TypeScript, Vitest) |

```
office/
  contracts/        JSON Schemas, OpenAPI, MCP tool definitions, CHANGES.md
  fixtures/         synthetic workbooks and PDFs with generators and manifests
  desk/             Python package "desk"
    desk/normalize/ desk/xlsx/ desk/model/ desk/pdf/ desk/store/ desk/nc/ desk/llm/
    desk/desks/ desk/pipeline/ desk/ledger/ desk/quality/ desk/api/ desk/mcp/
    migrations/     tests/     docker/
  review/           Desk app (React)
  eval/             synthetic round-trip suite, public benchmark runners, scorers
  bench/            harness runner
  deploy/           Compose files and Ansible roles
  dev/              local end-to-end stack
```

## 3. Package map

"Mac" means buildable and testable now on a Mac with Docker, using fakes or small local models. "Infra" means it needs the owner's servers, GPUs or Active Directory.

| ID | Package | Wave | Depends on | Runs on |
|---|---|---|---|---|
| P00 | Contracts and skeleton | 0 | - | Mac |
| T0 | Structure fixtures | 0 | - | Mac |
| T1 | Purchases and logistics fixtures | 0 | - | Mac |
| N1 | Numbers and digits | 1 | P00 | Mac |
| N2 | Dates and calendars | 1 | P00 | Mac |
| N3 | Identifiers, match keys, aliases | 1 | P00 | Mac |
| X1 | Workbook reader and fingerprint | 1 | P00, T0, T1 | Mac |
| X2 | Surgical patcher | 1 | P00, T0, T1 | Mac |
| X3 | Calculation engines | 1 | P00, T0, T1 | Mac (Aspose: licence) |
| W1 | Formula parser and reference resolver | 1 | P00, T1 | Mac |
| W2 | Rule language and evaluator | 1 | P00, T1 | Mac |
| P1 | PDF ingest, text-layer gate, rendering | 1 | P00, T0 | Mac |
| S1 | Database schema and work queue | 1 | P00 | Mac |
| S2 | Evidence store | 1 | P00 | Mac |
| S3 | Audit chain | 1 | P00 | Mac |
| L1 | Model client, fake gateway, one-shot step runner | 1 | P00 | Mac |
| NC1 | Nextcloud client and provisioning calls | 1 | P00 | Mac |
| R0 | Desk app shell, three languages, RTL | 1 | P00 | Mac |
| G1 | Evaluation harness without a test set | 1 | P00 | Mac |
| F1-F9 | Forge changes (nine packages) | 1 | - (F8: P00) | Mac |
| X4 | Cell diff | 2 | X1 | Mac |
| X5 | Post-apply proof | 2 | X1, X2 | Mac |
| X6 | Operation resolver and hygiene rules | 2 | X1, N1-N3 | Mac |
| W3 | Formula dependency graph | 2 | X1, W1, X3 | Mac |
| W4 | Structure discovery | 2 | X1, N1-N3 | Mac |
| W7 | Model store, versions, model diff | 2 | S1 | Mac |
| P2 | Reader adapters | 2 | P1, L1 | Mac (real readers: Infra) |
| NC2 | File events, index sync, sweep | 2 | NC1, S1 | Mac |
| DK1 | Desks, roles, policies | 2 | S1 | Mac |
| F10 | Harness bench | 2 | F1-F4, G1 | Mac (real numbers: Infra) |
| W5 | Link discovery | 3 | W1, W4 | Mac |
| W6 | Rule miners | 3 | W2, W3, W4 | Mac |
| W8 | Impact analysis | 3 | W2, W3, X2, X3, X4, X6 | Mac |
| P3 | Extraction, consensus, citations | 3 | P1, P2, N1-N3, L1, S1, S2 | Mac |
| K1 | Reconciliation and findings ledger | 3 | S1, N1-N3 | Mac |
| H1 | Human-change capture | 3 | NC2, X4, S3, W2, W7 | Mac |
| W9 | Onboarding and model lifecycle | 4 | W4-W8, X5, NC1, S1 | Mac |
| C1 | Change sets: preview, propose, validate, tier | 4 | S1-S3, X2, X5, X6, W8, L1, DK1 | Mac |
| A1 | Desk API, live stream, sign-in | 4 | S1, DK1, K1, W7 | Mac |
| R1 | Decisions inbox screen | 4 | R0 | Mac |
| R2 | Change review screen with impact report | 4 | R0 | Mac |
| R3 | Findings, timeline, AI staff, metrics screens | 4 | R0 | Mac |
| R4 | Workbook model screens | 4 | R0 | Mac |
| R5 | Desk setup screens | 4 | R0 | Mac |
| C2 | Checker step | 5 | C1, P3 | Mac |
| C3 | Decisions and approvals | 5 | C1, DK1 | Mac |
| M1 | MCP server and `desk` command | 5 | C1, P3, NC1, W7 | Mac |
| DK2 | Desk provisioning | 5 | DK1, NC1, F7 | Mac |
| C4 | Apply, re-base, revert | 6 | C1, C3, NC1, X5, W8 | Mac |
| B1 | Forge bridge and notifications | 6 | C1, M1, NC1, DK2 | Mac |
| V1 | Learning capture and replay | 6 | C3, H1, P3, L1 | Mac |
| V2 | Shadow mode and autonomy ladder | 6 | C1, C3, H1 | Mac |
| V3 | Machine mutation tests | 6 | C1, C2 | Mac |
| Q1 | Reviewer canaries, sampling, metrics | 6 | C3, A1 | Mac |
| E1 | Local end-to-end stack and test | 7 | all above | Mac |
| D1 | Deployment roles | 7 | E1 | Mac to write, Infra to run |
| I1, I2, I4-I9 | Infrastructure, checks, go-live | alongside | section 11 | Infra |

R1-R5 build against the mock server generated from the OpenAPI contract in R0. W7, X6 and W8 are built against the expected-model files in the T1 manifest, so they do not wait for discovery.

---

## 4. Wave 0

### P00 Contracts and skeleton
- **Goal.** Fix every shared shape so the other packages can be built in parallel.
- **Outputs.** In `office/contracts/`:
  - `ops.schema.json`: `update_row(table, key, values)`, `set_cell`, `append_rows(table, rows)`, `add_file`, `move`, `rename`, `tag`; and the resolved cell-level form (`ResolvedOp`: write cell, append row at index) that the patcher consumes.
  - `workbook_model.schema.json`: tables (sheet, range, header rows, totals rows), columns (type, input or calculated, required, locale), keys, links (kind: formula lookup, validation list, value inclusion; from and to table and column; workbook id for cross-workbook), dependency-graph summary, rules, unresolved items, engine self-test result, editor compatibility note.
  - `rule.schema.json`: kinds `row_arithmetic, total_coverage, running_balance, cross_equality, check_cell, formula_uniformity, unique, sequence, referential, date_order, status_domain, status_transition, unit_consistency, required`; a small expression grammar; tolerance; support; exceptions; source; status `inferred | confirmed | rejected | waived`.
  - `impact_report.schema.json`: direct cells; dependents by sheet and workbook; values moved (before, after, both engines); rule results split into held, newly violated, newly satisfied, pre-existing; formula-integrity results; unresolved.
  - `model_diff.schema.json`, `change_set.schema.json` (states `draft, validating, rejected_by_checks, waiting_approval, approved, applying, applied, stale, reverted, failed, shadow`), `citation.schema.json`, `extraction.schema.json`, `desk.schema.json` (roles, attached folders, thresholds, single-approver flag, autonomy level per workbook and task type), `finding.schema.json`, `decision.schema.json`, `event.schema.json`, `eval_example.schema.json` (inputs, label, strength `weak | strong`), `shadow_comparison.schema.json`, `check_result.schema.json`.
  - `openapi.yaml` (Desk API) and `mcp_tools.json` (`library_search`, `library_list`, `file_info`, `checkout`, `workbook_model`, `get_extraction`, `xlsx_inspect`, `preview_change_set`, `propose_change_set`, `change_set_status`, `next_items`, `complete_item`, `open_finding`, `ask_human`, `desk_metrics`).
  - Pydantic models in `office/desk/desk/types.py`; generated TypeScript types in `office/review/src/api/types.ts`; project scaffolding and `office/README.md`.
- **Interfaces.** Protocol stubs in `desk/interfaces.py`: `Normalizer`, `CellSource`, `WorkbookReader`, `Patcher`, `Recalculator`, `PrecedentTracer`, `FormulaParser`, `DependencyGraph`, `RuleEvaluator`, `ModelStore`, `ImpactAnalyzer`, `Differ`, `Prover`, `EvidenceStore`, `AuditLog`, `ModelClient`, `Reader`, `LibraryClient`, `Queue`.
- **Acceptance.** Every schema validates against its meta-schema; one valid and one invalid example per schema with a test; pydantic models round-trip the examples; TypeScript types generate; `mcp_tools.json` contains no tool that writes, deletes or shares.

### T0 Structure fixtures
- **Goal.** Small workbooks and PDFs that exercise every structure the engine must preserve or read.
- **Outputs.** `office/fixtures/structure/` with a deterministic generator, generated files and `manifest.json`. Workbooks: plain table; table object with formula columns; RTL sheet; Persian and Arabic text; both digit sets stored as text; merged cells; conditional formatting incl. the extended kind; data validation; defined names; a chart; a pivot with cache; an image; comments; a `.xlsm` with a macro part; rich-text shared strings; inline strings; dates as serials and as text; error cells; an XML-bomb file. Structures no library can author are written as raw package parts. PDFs: born-digital English, Persian and Arabic invoices; a broken (visual-order) text layer; an image-only scan; a bank statement with running balance.
- **Acceptance.** Same bytes on rerun; manifest lists every feature and expected values; each workbook opens in LibreOffice headless.

### T1 Purchases and logistics fixtures
- **Goal.** A realistic multi-sheet, multi-workbook fixture for the workbook model, with known answers.
- **Outputs.** `office/fixtures/purchases/`:
  - `Purchases.xlsx` with sheets `Suppliers` (code, names in Persian and English, currency, IBAN), `Items`, `FX` (currency, rate), `PO` (number, date, supplier code, status), `PO_Lines` (PO number, item code, quantity, unit price, currency, amount = quantity x price, rate by `XLOOKUP` into `FX`, amount in AED), `Shipments` (ship and delivery dates, status), `Invoices`, `Payments` (running balance per supplier), `Summary` (`SUMIFS` per supplier, structured references, defined names, a check cell comparing two totals). At least 1,200 line rows.
  - `خرید.xlsx`: the same workbook with Persian headers, an RTL sheet, Persian digits and Jalali dates as text in some columns; and an Arabic-header variant with Hijri dates.
  - `Logistics.xlsx`, which reads `Purchases.xlsx` through external links.
  - A history of six versions of `Purchases.xlsx`: rows added, statuses advancing, and a column added in version 5.
  - Seeded faults, each listed in the manifest: six row-arithmetic exceptions, one orphan supplier code, one delivery date before its ship date, one duplicate invoice number, one constant typed over a calculated cell, one `SUM` range that misses the last row, one lookup key mixing Arabic ي and Persian ی, one `INDIRECT` formula.
  - `manifest.json`: the expected workbook model, expected precedents and dependents for listed cells, expected rules with support and exceptions, expected status transitions, the expected model diff for version 5, and at least eight change-set scenarios with expected impact reports (for example: appending a line moves the supplier's `Summary` total, the supplier balance and one cell in `Logistics.xlsx`; an amount ten times too large violates row arithmetic; an unknown supplier code violates referential integrity).
- **Acceptance.** Deterministic; the manifest's model, rules and impact reports follow the shapes agreed with P00 (validated in P00's example tests once both land); LibreOffice headless reproduces the manifest's values (Aspose.Cells is checked in X3).

---

## 5. Wave 1: independent foundations

### N1 Numbers and digits
- **Paths.** `desk/normalize/numbers.py`, tests.
- **Interface.** `parse_amount(raw, field, locale_hint) -> Amount{raw, value: Decimal|None, unit, multiplier, flags[]}`; `to_ascii_digits(raw)`.
- **Acceptance.** Table-driven tests: both digit sets; `٬ , ،` as thousands; `٫ .` as decimal; `/` as decimal in Persian amounts flagged `ambiguous_slash`; parentheses and trailing minus; mixed digit sets flagged; bidi controls stripped; Rial, Toman (x10, flagged), AED; header multipliers in three languages; never raises, returns `value=None` with a flag. Property test: `parse(format(x)) == x` for each style.

### N2 Dates and calendars
- **Paths.** `desk/normalize/dates.py`, tests.
- **Interface.** `parse_date(raw, calendar_hint) -> DateValue{raw, iso, calendar, flags[]}`; `to_calendar(iso, calendar)`; `month_bounds(calendar, year, month)`.
- **Acceptance.** Jalali by the 33-year rule (1399, 1403, 1408 leap; 1404 not) with a pinned table of 50 dates; Hijri by Umm al-Qura with a pinned table; month names in three languages; Gregorian as day/month/year; years 1300-1499 without a calendar signal return `unknown` with `ambiguous_calendar`; future-date cross-check between calendars.

### N3 Identifiers, match keys, aliases
- **Paths.** `desk/normalize/ids.py`, `keys.py`, `aliases.py`, tests.
- **Interface.** `validate_iban`, `validate_card`, `validate_ir_national_id`, `validate_trn_format`; `match_key(text, lang)`; `detect_script(text)`; `looks_identical(a, b)`; `AliasTable.resolve(name)`.
- **Acceptance.** IBAN mod-97 for UAE and Iranian Sheba; Luhn; Iranian national ID; TRN format only; Persian and Arabic key folding without altering stored values; half-space kept in display, removed in keys; lookalike detection.

### X1 Workbook reader and fingerprint
- **Goal.** One streaming extractor used by the checks, the model and the screens.
- **Paths.** `desk/xlsx/reader.py`, `fingerprint.py`, tests.
- **Interface.** `read_cells(path, sheets=None) -> Iterator[CellRecord{sheet, ref, formula, formula_r1c1, value, type, number_format, style_hash, merged_in, has_comment, has_link}]` with shared formulas expanded; `read_structure(path) -> WorkbookStructure{sheets (name, state, rtl, used range), table_objects, defined_names, data_validations, conditional_formats, external_links (target path per link id), protection, has_macros}`; `fingerprint(path) -> Fingerprint`; `inspect(path, sheet, range)` for the bot tool; `as_cell_source(path) -> CellSource`.
- **Acceptance.** Fingerprint and structure of every T0 and T1 workbook match the manifests; shared formulas in `PO_Lines` expand to the right relative formula per row; external link targets resolve to `Purchases.xlsx`; values come from python-calamine and agree with the manifest; XML goes through defusedxml and the XML-bomb fixture is rejected; a 200,000-row sheet is read in bounded memory; nothing in this module can save a workbook.

### X2 Surgical patcher
- **Paths.** `desk/xlsx/patcher.py`, tests.
- **Interface.** `apply_cell_ops(src, ops: list[ResolvedOp], dst) -> PatchReport`; `inject_cached_values(path, values)`. Input is already resolved to cells (X6 resolves `update_row` and `append_rows` to cells).
- **Behaviour.** Edit only target cell elements in the sheet part; append to shared strings; keep style indexes; for appended rows copy the previous row's styles, fill calculated columns down in relative form, extend the table reference and sheet dimension; set recalculation on load; clear cached values of formula cells; copy every other part byte for byte with zip order and compression preserved; refuse a formula cell, a non-anchor merged cell or a missing sheet.
- **Acceptance.** For every T0 and T1 workbook and scripted ops: only expected parts differ; all others byte-identical; result opens in LibreOffice; macro part and RTL flag untouched; an appended `PO_Lines` row inherits its three formulas and the table grows; refused ops raise typed errors and write nothing.

### X3 Calculation engines
- **Paths.** `desk/xlsx/recalc.py`, `desk/docker/recalc-lo.Dockerfile` (LibreOffice pinned, 24.8 or later), `desk/docker/recalc-aspose.Dockerfile`, tests.
- **Interface.** `Recalculator.recalculate(files: list[Path], main: Path) -> RecalcResult{values, errors, uncomputed, engine, version}` where `files` includes linked workbooks placed so external links resolve; `PrecedentTracer.trace(path, cells) -> dict[cellref, list[ref]]`; `compare(a: RecalcResult, b: RecalcResult) -> list[Disagreement]`.
- **Behaviour.** Throwaway copies in containers with no network; never returns a saved workbook; timeouts and memory limits; warm worker pool. Two back-ends behind the same interface: LibreOffice (UNO) and Aspose.Cells.
- **First task.** Confirm that each engine exposes precedent tracing and can recalculate `Logistics.xlsx` against a changed `Purchases.xlsx` in the sandbox; record what works in the README. If an engine cannot, say so; W3 and W8 then use the other engine alone for that function.
- **Acceptance.** T0 and T1 values match the manifests on LibreOffice (and on Aspose under the `aspose` marker); changing a `PO_Lines` quantity moves the `Summary` total and the linked `Logistics.xlsx` cell; unknown functions are reported as `uncomputed`; no network attempt on external links; clean timeout on a pathological file.

### W1 Formula parser and reference resolver
- **Goal.** Turn any formula into the set of things it reads.
- **Paths.** `desk/model/formula.py`, tests.
- **Interface.** `parse(formula, ctx: FormulaContext{sheet, cell, defined_names, tables, external_links}) -> ParsedFormula{refs: list[Ref], functions, dynamic: bool, volatile: bool, r1c1}`; `Ref` kinds: cell, range, whole column or row, cross-sheet, 3D, defined name (resolved), structured reference (`Table[Column]`, `[@Column]`, `#Totals`, `#This Row`), external workbook; `lookup_signature(parsed) -> LookupUse|None` for `VLOOKUP`, `XLOOKUP`, `INDEX/MATCH`, `SUMIFS`, `COUNTIFS`, `SUMPRODUCT` criteria.
- **Behaviour.** Tokenise with openpyxl's tokenizer; resolve references ourselves; `INDIRECT`, `OFFSET` and unknown functions set `dynamic` and are never guessed; no evaluation.
- **Acceptance.** A table of at least 150 formulas incl. every kind above, quoted sheet names in Persian and Arabic, absolute and mixed references, array formulas, `LET` and `LAMBDA` names, `_xlfn.` prefixes; every formula in the T1 workbooks parses and its references equal the manifest's precedents; never raises on malformed input.

### W2 Rule language and evaluator
- **Goal.** One engine that checks any rule against any workbook version.
- **Paths.** `desk/model/rules.py`, tests.
- **Interface.** `RuleEvaluator.check(rule, source: CellSource, model, values: RecalcResult|None) -> RuleResult{ok, support: (held, tested), violations: [{table, key, cells, expected, actual}]}`; `check_all(rules, ...)`; `compare(before: list[RuleResult], after: list[RuleResult]) -> RuleDelta{held, newly_violated, newly_satisfied, pre_existing}`.
- **Behaviour.** All kinds in `rule.schema.json`; a small safe expression evaluator over named columns (no Python `eval`); numeric tolerance; values normalised with N1-N3; cross-workbook rules take several sources.
- **Acceptance.** Built against the expected-model file in the T1 manifest: every seeded fault is reported under the right rule with the right rows; `compare` separates pre-existing from new violations in the manifest scenarios; 100,000 rows checked for ten rules within 5 seconds; a malformed expression is rejected at load.

### P1 PDF ingest, text-layer gate, rendering
- **Paths.** `desk/pdf/ingest.py`, `textlayer.py`, `render.py`, tests.
- **Interface.** `ingest(path) -> PdfDoc`; `page_text(doc, n) -> list[Word{text, box}]`; `gate(doc, n) -> GateResult{trust, reasons[]}`; `render(doc, n, dpi) -> PNG`; `detect_script(page)`.
- **Acceptance.** The broken-text-layer fixture is gated out, clean ones pass; word boxes match the manifest; image-only page returns `trust=false`; deterministic rendering at 300 DPI.

### S1 Database schema and work queue
- **Paths.** `desk/store/models.py`, `desk/migrations/`, `desk/store/queue.py`, tests.
- **Outputs.** Tables: `desks`, `desk_members`, `desk_folders`, `forge_instances`, `employees`, `files`, `file_versions`, `workbook_models`, `model_versions`, `model_rules`, `extractions`, `extraction_fields`, `change_sets`, `change_ops`, `impact_reports`, `check_results`, `decisions`, `approvals`, `findings`, `human_changes`, `aliases`, `autonomy_levels`, `shadow_comparisons`, `eval_examples`, `mutation_runs`, `canaries`, `jobs`. Desk is the tenant key on every table, with row-level security by desk membership.
- **Interface.** `Queue.enqueue(kind, payload, desk, priority, dedupe_key)`, `claim` (`FOR UPDATE SKIP LOCKED`), `complete`, `fail(retry_in)`, `park(until|event)`; waiting decisions are rows with a status and an `escalate_at` time.
- **Acceptance.** Migrations apply and roll back; two workers never claim one job; dedupe works; parked jobs resume; a member of desk A cannot read desk B; a killed worker's job is reclaimed.

### S2 Evidence store
- **Paths.** `desk/store/evidence.py`, tests.
- **Interface.** `EvidenceStore.put(bytes|path, kind) -> sha256`, `get`, `exists`, `stat`; content-addressed; never overwrites or deletes. Back-ends: `FsEvidenceStore` (write-once tree on the `desk-evidence` volume) and `S3EvidenceStore` (versioned bucket with optional Object Lock, for Ceph).
- **Acceptance.** Identical content stored once; forged hash refused; both back-ends pass one suite (S3 against a local S3-compatible test server); a copy tool moves a store from one back-end to the other and verifies every hash.

### S3 Audit chain
- **Paths.** `desk/store/audit.py`, migration, tests.
- **Interface.** `AuditLog.append(event) -> seq`; `verify(from, to)`; `checkpoint() -> Checkpoint{seq, root_hash, signature}`.
- **Acceptance.** Insert-only role; update and delete rejected by trigger; each row carries the previous hash; `verify` names the first altered row; 20 concurrent appenders keep the chain unbroken; checkpoints verify with the public key and are written to the evidence store.

### L1 Model client, fake gateway, one-shot step runner
- **Paths.** `desk/llm/client.py`, `steps.py`, `fake_gateway.py`, tests.
- **Interface.** `ModelClient.json(alias, system, user, schema, images=None)` (OpenAI-compatible, JSON-schema response format, temperature 0, no tools); `run_step(step, inputs) -> StepResult{output, model, family, tokens_in, tokens_out, attempts}` with schema validation, one retry, then escalation along the step's ladder; every call tagged with desk, step and item.
- **Fake.** A server speaking the same API with scripted answers that can return invalid JSON, time out or disagree; it also serves `/v1/messages` for Forge tests and records every request for assertions.
- **Acceptance.** Invalid output retried once then escalated; order `fast`, `build`, then "needs a person"; no silent downgrade; tokens recorded; base URLs outside an allowlist of internal hosts are refused.

### NC1 Nextcloud client and provisioning calls
- **Paths.** `desk/nc/client.py`, `provision.py`, tests, `office/dev/nextcloud/`.
- **Interface.** `LibraryClient.stat`, `list`, `download`, `versions`, `download_version`, `upload(path, bytes, if_match_etag)`, `lock`, `unlock`, `set_version_label`, `notify`, `move`, `tag`, `editing_sessions(file)`; provisioning: `create_team_folder`, `set_acl`, `create_service_account`, `create_app_password`, `list_shares_with(account)`.
- **Acceptance (against a Nextcloud container).** Stale-ETag upload fails with a typed conflict; a foreign lock gives a typed "locked" error; lock, write, unlock makes exactly one version; a read account cannot write; a team folder with ACLs for a read account and an applier account is created end to end; a folder shared with the applier account is discovered; the README records which Nextcloud apps and versions were used and which calls need an admin credential.

### R0 Desk app shell, three languages, RTL
- **Paths.** `office/review/` (scaffold, routing, layout, auth stub, API client, mock server from `openapi.yaml`, i18n).
- **Outputs.** Navigation (Decisions, Changes, Workbooks, Findings, Activity, AI staff, Desk settings); English, Persian and Arabic strings; mirrored layout; bundled fonts; `dir="auto"` on content; shared components `Amount`, `DateValue`, `PageRegion` (page image with highlight boxes), `RuleSentence` (a rule rendered in the user's language with the workbook's header names), `LiveStream` hook.
- **Acceptance.** Playwright: language switch flips direction; mixed-direction row renders correctly; `PageRegion` box positions at two zoom levels; no request leaves the app's origin; mock server serves every route.

### G1 Evaluation harness without a test set
- **Paths.** `office/eval/`, tests.
- **Outputs.**
  - Synthetic round-trip suite: render invoices and statements from known values in the three languages, both digit sets and three calendars, with fonts, layouts and scan degradation; read them back through a `Reader` and score exact match. Labelled in every report as a regression test, not accuracy.
  - Public benchmark runners: a loader and scorer for public spreadsheet-agent tasks (SpreadsheetBench format) and public Arabic and Persian OCR sets, reading from an internal mirror path; no download at run time.
  - Scorers: field exact match after normalisation; workbook task passes only if every target cell matches and nothing else changed; tool-call validity.
  - Report format that always states data kind (`synthetic`, `public`, `production`) and counts.
- **Acceptance.** Scorers tested on tiny synthetic sets with known scores; a report without a data-kind label cannot be produced; runners skip cleanly when the mirror path is absent.

### Forge changes (all under `server/`)

**F1 Allow a private MCP address.**
- **Why.** `src/mcphub.ts` refuses private addresses; `allowPrivate` (line 88) can only be set by tests.
- **Change.** Add `FORGE_ALLOW_PRIVATE_MCP` to `src/env.ts`; use it in `checkUrl` (line 186) and the second `checkPublicUrl` call (line 732), mirroring `FORGE_ALLOW_PRIVATE_PROVIDER` and `checkProviderUrl` in `src/gateway.ts`. Document in `docs/SETUP.md`.
- **Acceptance (`test/mcp.test.ts`).** Refused without the flag with a message naming it; accepted with it and reachable through `proxyMcp`; link-local and metadata addresses stay refused.

**F2 Tell the harness and the chat lane the real context window.**
- **Why.** `KNOWN_WINDOWS` in `src/gateway.ts` (line 73) answers 1,000,000 for the Claude tier ids even when mapped to a local model; `agentEnv` in `src/agents.ts` (line 532) passes nothing about the window.
- **Change.** Settings `MODEL_CONTEXT_WINDOW` and per-tier overrides. `listedWindow` skips `KNOWN_WINDOWS` for non-official hosts and prefers the setting, then `/models`. `agentEnv` sets the harness's window, compaction and output-limit variables explicitly (candidates in the pinned binary: `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`, `CLAUDE_CODE_MAX_OUTPUT_TOKENS`; the pass-through pattern on line 537 does not match the third).
- **First task.** Establish by experiment against the fake gateway which variable makes the pinned SDK compact before the limit; record it.
- **Acceptance.** Unit tests; a run against the fake gateway with a 32k window never sends a request estimated above 32k tokens.

**F3 Harden the Anthropic-compatible path.**
- **Why.** For a non-official host `callProvider` (`src/gateway.ts`, lines 132-156) removes only `fallbacks` and `thinking.block_binding`.
- **Change.** If a request with `output_config.format` gets 400, 404 or 422, retry without it and apply `jsonOnly`, as the OpenAI branch does (lines 165-176). If `count_tokens` returns 404 or 405, use F4's estimator. Send a stable `x-forge-session` header (chat or run id) from `src/runproxy.ts` `forwardModelCall` and the chat lane.
- **Acceptance (`test/gateway.test.ts`).** Each fallback exercised against a stub; official-host path unchanged; header present on local-host calls only.

**F4 Harden the OpenAI translation.**
- **Why.** In `src/openai.ts`: `parseArgs` (line 123) turns invalid arguments into `{}`; `fromChatStream` (line 158) reads only `delta.content` and `delta.tool_calls`; `toolResultText` (line 28) turns images into "[image]". In `src/gateway.ts` (line 181) `count_tokens` is characters / 4.
- **Change.** `strict: true` on tool definitions; invalid JSON becomes an input that fails schema validation and carries the raw text; drop `reasoning_content` and strip `<think>` spans in streams; token counts through the provider's tokenize endpoint, else a script-aware estimate; optional `MODEL_VISION_TIERS` to hoist tool-result images into a user message.
- **Acceptance (`test/gateway.test.ts`).** One test per item, incl. a Persian paragraph estimated at least twice the old figure and a think span split across chunks.

**F5 Steer bots off files they cannot read.**
- **Change.** In `canUseTool` (`src/agents.ts`), deny `Read` on images and PDFs for tiers outside `MODEL_VISION_TIERS`, and on workbooks always, naming the Desk tools.
- **Acceptance.** Policy tests per file type and tier.

**F6 Per-team compute budget.**
- **Why.** `src/meter.ts` has only global limits; `spend` rows already carry `chat_id`.
- **Change.** Optional daily limit per team, checked where runs start and routines tick; in the settings API and screen.
- **Acceptance (`test/governance.test.ts`).** Over-limit team cannot start a run; others unaffected; global limits and kill switch still apply.

**F7 Desk team preset, creatable through the API.**
- **Change.** In `src/architect.ts`, a preset `Design` needing no model call: Desk Manager (lead, build), Intake Clerk, Bookkeeper, Reconciler, Archivist; `talk: "lead"`; charter from `DESIGN.md` sections 3, 4 and 7; heartbeat off. An authenticated endpoint creates a team from the preset and returns its ids, so the Desk service can provision teams. A team setting that leaves the shared personal memory store unmounted (`teamMounts` in `src/team.ts`), on for desk teams.
- **Acceptance.** Preset team created through the endpoint with five bots and the right settings and no model call; its machine has no mount of the shared store (`test/blueprint.test.ts`, `test/team.test.ts`).

**F8 Desk skill.**
- **Change.** `src/seed/desk-files/`: `SKILL.md` (read the workbook model first; address rows by table and key; preview and read the impact report before proposing; every value needs a citation; never write workbooks; what to do on a rejected change set) and scripts: `desk fetch <checkout-id>` into `/workspace/in`, `desk inspect`, pandas matching helpers. Seeded through `seedSkills` in `src/improve.ts`. Tool names from `office/contracts/mcp_tools.json`.
- **Acceptance (`test/skills.test.ts`).** Seeded read-only; `desk fetch` writes a read-only file and refuses paths outside `/workspace/in`.

**F9 Data libraries in the team image.**
- **Change.** `deploy/workspace.Dockerfile`: bake in pandas, openpyxl, python-calamine, defusedxml, lxml; build arguments for internal apt and Python mirrors.
- **Acceptance.** Built image imports all five; build succeeds against a local mirror container.

---

## 6. Wave 2

### X4 Cell diff
- **Paths.** `desk/xlsx/diff.py`. Depends on X1.
- **Interface.** `diff(before, after, recalc_before, recalc_after) -> Diff{direct, ripple, format_only, added, removed, parts_changed, lookalikes}`.
- **Acceptance.** Patched cells are `direct`, moved totals `ripple`; ي/ی swaps and digits-as-text reported as `lookalikes`; part changes reported; keyed tables align by key.

### X5 Post-apply proof
- **Paths.** `desk/xlsx/proof.py`. Depends on X1, X2.
- **Interface.** `prove(before, after, resolved_ops) -> Proof{ok, violations[]}`; `self_test(path) -> SelfTest` (no-op patch and a reversible patch must both pass).
- **Acceptance.** Passes on every X2 result; names the violation for an extra cell, a changed formula, a style index, an untouched part, a count; 200 random single-byte mutations of untouched parts are all caught.

### X6 Operation resolver and hygiene rules
- **Paths.** `desk/xlsx/resolve.py`, `hygiene.py`. Depends on X1, N1-N3; uses the T1 expected model.
- **Interface.** `resolve(ops, model, source) -> list[ResolvedOp] | list[OpIssue]` (table and key to cells; next row for appends; type, calendar and unit checks per column; refuses calculated columns and unknown keys); `check_hygiene(before, after, diff) -> list[HygieneResult]` (protection unchanged; no new external links, macros, volatile functions or data-leaking functions; defined names intact).
- **Acceptance.** `update_row` on `PO` by PO number resolves to the right cells in the Latin, Persian and Arabic variants; duplicate or missing keys are issues, not guesses; a new `=IMAGE("http://...")` is caught; a Toman value in a Rial column is flagged.

### W3 Formula dependency graph
- **Goal.** Know everything that depends on any cell, across sheets and workbooks.
- **Paths.** `desk/model/graph.py`. Depends on X1, W1, X3.
- **Interface.** `DependencyGraph.build(workbooks: list[WorkbookRef]) -> Graph`; `precedents(ref, transitive=False)`, `dependents(ref, transitive=True) -> list[Region]` (results grouped by sheet and workbook); `unresolved() -> list[Region]`; `to_summary()` for the model; `verify(tracer: PrecedentTracer, sample) -> list[Mismatch]`.
- **Behaviour.** Nodes are formula regions (runs of one relative formula) and input ranges; edges keep ranges, with an interval index; cross-workbook edges by library file id through external links; dynamic formulas are conservative: marked unresolved and treated as depending on everything they could reach.
- **Acceptance.** Precedents and dependents equal the T1 manifest for every listed cell, incl. `PO_Lines` quantity to `Summary` to `Logistics.xlsx`; the `INDIRECT` cell is listed as unresolved; `verify` against LibreOffice (and Aspose under its marker) reports no mismatch on 500 sampled cells; a workbook with 200,000 formula cells builds within 60 seconds and answers a transitive query within 100 ms.

### W4 Structure discovery
- **Goal.** Find tables, headers, columns and keys without being told.
- **Paths.** `desk/model/discover.py`. Depends on X1, N1-N3.
- **Interface.** `discover_structure(source, structure) -> list[TableModel]` with header rows (multi-row, merged, bilingual), totals rows, column types and locale (digit set, calendar, currency, unit), input versus calculated, required, candidate keys with uniqueness evidence, confidence per item.
- **Acceptance.** On the three T1 variants the discovered tables, columns, types and keys equal the manifest; headers in Persian and Arabic and an RTL sheet are handled; a sheet with two tables side by side and one with a title block above the header are split correctly (T0 additions allowed in this package's own test folder); nothing is reported with confidence above 0.9 that the manifest marks wrong.

### W7 Model store, versions, model diff
- **Paths.** `desk/model/store.py`, `modeldiff.py`. Depends on S1; uses T1 expected models.
- **Interface.** `ModelStore.save(file_id, file_version, model) -> model_version`; `get(file_id, at_version)`; `confirm(rule_id|item, by)`, `reject`, `waive`; `diff(a, b) -> ModelDiff` (tables, columns, links, formula regions and rules added, removed or changed; support changes); `classify(diff) -> rows_only | additive | structural`.
- **Acceptance.** The version 5 fixture yields the manifest's model diff, classified `structural`; row-only versions create no new model version; confirmations survive a re-discovery that leaves the item unchanged and are dropped, with a note, when it changed; every state change is appended to the audit log.

### P2 Reader adapters
- **Paths.** `desk/pdf/readers/` (`paddle_vl.py`, `qwen_vl.py`, `abbyy.py`, `tesseract.py`). Depends on P1, L1.
- **Interface.** `Reader.read_page(image, lang_hint) -> PageRead`; `read_fields(image, schema)` for the vision-language reader; `read_crop(image)`; each result carries engine name, version and family.
- **Acceptance.** Tesseract reads the T0 scans with boxes; model-backed adapters handle recorded and malformed responses from the fake gateway; the ABBYY adapter passes the same suite under the `abbyy` marker; the G1 round-trip suite runs through each adapter.

### NC2 File events, index sync, sweep
- **Paths.** `desk/nc/events.py`, `desk/pipeline/index.py`. Depends on NC1, S1.
- **Behaviour.** Webhook receiver with a shared-secret header and de-duplication; file and version index per desk over its attached folders; a sweep every 10 minutes by ETag; folder rules for new desks.
- **Acceptance.** Upload, modify, move and delete reach the index by webhook and, with webhooks off, by sweep; forged webhooks rejected; duplicates enqueue once; files outside attached folders are ignored.

### DK1 Desks, roles, policies
- **Paths.** `desk/desks/`. Depends on S1.
- **Interface.** `create_desk(owner, name) -> desk`; `set_roles` (people or AD groups; owner, approver, second approver, member, AI supervisor); `attach_folder`, `detach_folder`; `thresholds(desk, workbook, column)` (owner-set, else derived: M2 = 95th percentile of the column's history, N = 50 cells); `approval_policy(desk, tier, maker, on_behalf_of) -> required approvers`; single-approver mode for one-person desks; quotas.
- **Acceptance.** Anyone can create a desk; only owners change roles; the policy never returns the maker or the on-behalf-of user; a one-person desk is flagged single-approver on every policy result; derived thresholds match a hand-computed fixture.

### F10 Harness bench
- **Paths.** `office/bench/harness/`. Depends on F1-F4, G1.
- **Goal.** One command that runs a task list through a Forge instance on a chosen provider path and model and reports schema-valid tool-call rate, runs free of harness failure, turns, tokens per task, prefix reuse and wall time. Task sources: a synthetic suite over the T1 workbooks, and public spreadsheet tasks through G1's runner.
- **Acceptance.** Runs on a Mac against the fake gateway on both provider paths and optionally against a small local model; output states the data kind.

---

## 7. Wave 3

### W5 Link discovery
- **Paths.** `desk/model/links.py`. Depends on W1, W4.
- **Interface.** `discover_links(tables, parsed_formulas, structure, sources) -> list[Link]` from three sources: lookup formulas (`lookup_signature`), data-validation lists, and value inclusion (a column whose values are contained in another table's key with high coverage), within and across workbooks; each with evidence and coverage.
- **Acceptance.** All links in the T1 manifest are found with the right kind; the orphan supplier code appears as the link's exception; the mixed ي/ی key is reported as a lookalike mismatch; no link is proposed between unrelated numeric columns.

### W6 Rule miners
- **Paths.** `desk/model/miners/`. Depends on W2, W3, W4.
- **Interface.** `mine(model_so_far, source, graph, history: list[CellSource]|None) -> list[Rule]`, one miner per rule kind: row arithmetic (from the column formula, or by numeric fit where values are typed), totals and range coverage, running balance, cross-sheet equality, check cells, formula uniformity, uniqueness and sequence, referential (from links), date order, status domain, status transitions (from the version history), unit and currency consistency, required fields. Each rule carries support, exceptions and a plain-language template key.
- **Acceptance.** On T1 every rule in the manifest is mined with the manifest's support and exceptions; transitions come out of the six-version history and no backward transition is proposed; the hard-coded cell and the short `SUM` range are reported as exceptions of uniformity and coverage; on a sheet of random numbers no arithmetic rule is proposed.

### W8 Impact analysis
- **Goal.** For any change set, everything it affects, everywhere.
- **Paths.** `desk/model/impact.py`. Depends on W2, W3, X2, X3, X4, X6.
- **Interface.** `ImpactAnalyzer.analyze(ops, base_files, models) -> ImpactReport`.
- **Behaviour.** Resolve and patch copies; recalculate the workbook and every linked workbook with both engines; diff; list every dependent formula with before and after values, grouped by sheet and workbook; re-check every rule of every affected and linked workbook and split results with `compare`; formula integrity (no formula replaced, uniformity kept, aggregation ranges cover appended rows, no reference to empty or removed areas, no new error value anywhere); list anything unresolved; record engine disagreements per cell.
- **Acceptance.** Each T1 manifest scenario produces the expected report: the appended line moves the `Summary` total, the supplier balance and the `Logistics.xlsx` cell; the factor-of-ten amount is a new row-arithmetic violation; the unknown supplier code is a new referential violation; pre-existing seeded faults are reported as pre-existing, not new; an append next to the short `SUM` range is flagged for coverage; a change that reaches the `INDIRECT` cell is marked unresolved; a 50-row append on the 1,200-row workbook completes within 30 seconds.

### P3 Extraction, consensus, citations
- **Paths.** `desk/pipeline/extract.py`, `desk/pdf/consensus.py`. Depends on P1, P2, N1-N3, L1, S1, S2.
- **Behaviour.** Classify the document; trusted text or readers A and B per page; normalise; accept a field only when two independent readers agree and arithmetic and checksums hold; otherwise classic readers re-read the crop; unresolved fields become `disputed` with the crop stored; every value kept raw, normalised and parsed with page, box, readers and versions; cached by file hash; reader agreement statistics recorded per reader pair. Types in the first rollout: invoice, bank statement, generic letter.
- **Acceptance.** With scripted readers: agreement accepts; disagreement resolved by a classic reader; unresolved produces a disputed field and a decision; unbalanced invoice flagged; bilingual mismatch flagged; no model call on a repeated hash; every accepted field has a valid citation.
- **Hard requirement.** Text-layer words are never model input on the P1 gate alone (`GateResult.basis == "text_layer_gated"`): every one is cross-checked against an independent reading of the rendered page (vision reader or OCR) and dropped if the rendered page does not show it. What a person sees is what the model reads.

### K1 Reconciliation and findings ledger
- **Paths.** `desk/ledger/`. Depends on S1, N1-N3.
- **Behaviour.** Declared checks with schedules; first check kind: document to book. Prioritised match rules with ids. Findings with stable keys (reruns update, non-reproducing findings close). Rule exceptions from model discovery enter the same ledger. Ageing bands. Export as a workbook.
- **Acceptance.** Matching tests incl. aliases in three scripts and mixed calendars; rerun idempotence; self-closing; export matches the table.

### H1 Human-change capture
- **Paths.** `desk/pipeline/human_changes.py`. Depends on NC2, X4, S3, W2, W7.
- **Behaviour.** On a write by a person to an onboarded workbook: diff against the previous version; record a human change; check the workbook's rules and open findings for new violations (never block a person); detect edits to cells an AI wrote; mark waiting change sets for re-basing; hand the diff to the model lifecycle (W9) for drift detection.
- **Acceptance.** A user edit makes one record with the right cells and an audit event; an applier-account write does not; a user edit that breaks row arithmetic opens one finding; overwriting an AI-written cell is flagged as such.

---

## 8. Wave 4

### W9 Onboarding and model lifecycle
- **Paths.** `desk/pipeline/onboard.py`, `lifecycle.py`. Depends on W4-W8, X5, NC1, S1.
- **Behaviour.** Onboarding job: read structure, discover tables, links, graph and rules (fetching up to 20 past versions from Nextcloud for history mining and linked workbooks through their external links), run the engine self-test, build the editor compatibility note from the fingerprint, save model version 1, open findings for rule exceptions, raise a confirmation decision for the desk owner. A one-shot model step names tables and phrases rules in the user's language; it never changes the model. Lifecycle: on each new version classify the model diff; `rows_only` updates support; `additive` and `structural` raise a drift decision and hold AI writes to affected tables until accepted. A workbook that fails the self-test is marked read-only for AI with the reason.
- **Acceptance.** Onboarding `Purchases.xlsx` end to end against the Nextcloud container yields the manifest model, the seeded faults as findings and one confirmation decision, with `Logistics.xlsx` linked; onboarding the Persian variant yields rule sentences in Persian with the sheet's own header names; uploading version 5 raises a drift decision and holds writes to the changed table only; a corrupted workbook is marked read-only for AI.

### C1 Change sets: preview, propose, validate, tier
- **Paths.** `desk/pipeline/changeset.py`, `tier.py`. Depends on S1-S3, X2, X5, X6, W8, L1, DK1.
- **Interface.** `preview(desk, employee, ops, base_versions) -> Preview{impact_report, issues}` (nothing stored); `propose(...) -> change_set_id`; `validate(change_set_id)` (resolve, patch, proof, impact analysis, hygiene, evidence; pre-images and proposed files into the evidence store); `assign_tier(change_set) -> T0..T3` from thresholds, change type, bulk size, rule results, unresolved items, checker verdict and the workbook's autonomy level.
- **Acceptance.** A valid proposal reaches `waiting_approval` (or `shadow` on a shadow workbook) with its impact report; each failure kind reaches `rejected_by_checks` with machine-readable reasons; a confirmed-rule violation blocks; an unconfirmed-rule warning or an unresolved item gives T3; bounded resubmissions then a decision; multi-file sets validate all or none; a change set against a table held for drift is refused with that reason; every state change is audited.

### A1 Desk API, live stream, sign-in
- **Paths.** `desk/api/`. Depends on S1, DK1, K1, W7 and the contracts.
- **Behaviour.** FastAPI implementation of `openapi.yaml`; OpenID Connect against Keycloak; desk membership decides visibility; server-sent events for change sets, onboarding progress and AI staff activity; page images, crops and model data served with authorisation; deep links.
- **Acceptance.** Contract tests from `openapi.yaml`; a non-member gets 404; the stream replays from a cursor; sign-in works against the Keycloak container.

### R1 Decisions inbox screen
- **Paths.** `office/review/src/screens/Decisions/`. "Waiting for you" ranked by tier and amount; all decision kinds incl. model confirmation and drift; AI staff panel; delegation; batch review.
- **Acceptance (Playwright, mock server).** Live updates; keyboard-only approval; three languages; no approve control on one's own items.

### R2 Change review screen with impact report
- **Paths.** `office/review/src/screens/Change/`. Three panes: plan, checks and checker verdict; AG Grid diff table with context strip; evidence pane with page region. An Impact tab: dependent formulas grouped by sheet and workbook with before and after, rules held, newly violated, pre-existing, and unresolved items, each rule as a `RuleSentence`. Per-cell accept or reject; open in ONLYOFFICE read-only; typed confirmation for T3; lookalikes marked.
- **Acceptance.** Diff row highlights the right page region; RTL mirrored; a newly violated rule is shown above the fold and blocks the approve control when confirmed; 5,000 diff rows scroll smoothly.

### R3 Findings, timeline, AI staff, metrics screens
- **Paths.** `office/review/src/screens/{Findings,Activity,Staff,Metrics}/`. Findings with split view and actions; file timeline with revert; per-employee status; metrics incl. shadow agreement, mutation and canary catch rates, each labelled with its data kind.
- **Acceptance.** Playwright flows per action in three languages.

### R4 Workbook model screens
- **Paths.** `office/review/src/screens/Workbooks/`. Onboard button and progress; model view: tables and columns, a diagram of links between tables and workbooks, a dependents explorer (pick a cell, see what depends on it), rules with support and exceptions; confirm, reject, edit or waive per item, and "confirm all above a threshold"; drift view showing the model diff; autonomy level and its evidence; compatibility note.
- **Acceptance.** Playwright against mock data from the T1 manifest: confirm flow, drift acceptance, dependents explorer shows the cross-workbook path, rule sentences render in Persian and Arabic with the workbook's headers.

### R5 Desk setup screens
- **Paths.** `office/review/src/screens/Desk/`. Create a desk; roles; attach folders; thresholds; AI team status; quotas for IT.
- **Acceptance.** Playwright: create a desk, add an approver group, attach a folder; a member cannot edit roles.

---

## 9. Waves 5-7

### C2 Checker step
- **Paths.** `desk/pipeline/checker.py`. Depends on C1, P3.
- **Behaviour.** One-shot step given source evidence and the proposed values, never the maker's reasoning; verdict per value under a schema. The server picks the alias so the checker's family differs from the maker's.
- **Acceptance.** No maker text in the request (asserted on the fake gateway's log); same-family configuration refused at start-up; disagreement gives T3; `cannot_tell` at least T2.

### C3 Decisions and approvals
- **Paths.** `desk/pipeline/decisions.py`. Depends on C1, DK1.
- **Behaviour.** Kinds: change approval, disputed reading, finding ruling, model confirmation, model drift, filing ambiguity, question from an AI employee, shadow disagreement (optional answer). Routing by desk roles; delegation; escalation; never expires silently. Server-enforced: approver is neither maker nor on-behalf-of; T3 needs two approvers and a typed key figure (single-approver desks: one approver, typed figure, flagged); per-cell accept or reject narrows the change set and reruns validation.
- **Acceptance.** Each rule has a test that tries to break it through the API; escalation fires; partial approval re-validates; all actions audited.

### M1 MCP server and `desk` command
- **Paths.** `desk/mcp/server.py`, `desk/api/checkout.py`. Depends on C1, P3, NC1, W7.
- **Behaviour.** Exactly the tools in `mcp_tools.json`. One bearer token per AI employee (one Forge Connection per employee, scoped to that bot); the service enforces that employee's desk scope; rate limits; `workbook_model` returns tables, keys, input columns, links and confirmed rules; `preview_change_set` returns the impact report; `checkout` returns a one-time download id.
- **Acceptance.** Tool list equals the contract; no access outside the desk's attached folders; per-employee stop flag blocks proposals; download id works once; Forge's hub lists and calls the tools through `/mcp/<id>` with F1 enabled.

### DK2 Desk provisioning
- **Paths.** `desk/desks/provision.py`. Depends on DK1, NC1, F7.
- **Behaviour.** On desk creation: team folder (or attach an existing or shared folder), read account and applier account with ACLs, credentials stored encrypted; choose a Forge instance from the registry, create the desk team from the preset through F7's endpoint, one Connection per employee, one trigger, schedules and standing goals. Idempotent and resumable; a desk works without Forge (L0/L1 only) if no instance is available.
- **Acceptance.** Against the Nextcloud container and a Forge dev server: one call creates a working desk end to end; rerun changes nothing; a failure midway resumes; deleting a desk revokes accounts and tokens and leaves files untouched.

### C4 Apply, re-base, revert
- **Paths.** `desk/pipeline/apply.py`. Depends on C1, C3, NC1, X5, W8.
- **Behaviour.** Check stop flags and rate limits; read lock state and editor sessions. Idle and unchanged: lock, upload with `If-Match` as the applier, verify hash, inject cached values, prove against the pre-image, label the version, unlock. Locked or open: wait and notify, never force. Changed: re-base ops whose rows are untouched and rerun the full impact analysis; otherwise `stale`. Multi-file: lock all, abort if any moved, compensating restore, recorded. Revert is a new change set. Recovery routine for sets found in `applying`. Shadow change sets are never applied.
- **Acceptance.** One new version per file and a passing proof; a concurrent human edit leads to re-base with a fresh impact report or `stale`, never an overwrite; a held lock leads to waiting and a notification; an injected crash mid multi-file apply recovers consistently; revert restores identical pre-images; a proof failure restores the pre-image and raises an incident.

### B1 Forge bridge and notifications
- **Paths.** `desk/pipeline/bridge.py`. Depends on C1, M1, NC1, DK2.
- **Behaviour.** One batched event per desk to its Forge trigger (secret header, idempotency key; `deliver` in `server/src/triggers.ts` allows 256 KB and at most 120 events an hour); bots pull with `next_items`; triggers at Jalali and Hijri month boundaries; Nextcloud notifications with deep links.
- **Acceptance.** 500 queued items produce a bounded number of trigger calls; duplicates ignored; month-boundary triggers fire on the right day.

### V1 Learning capture and replay
- **Paths.** `desk/quality/capture.py`, `replay.py`. Depends on C3, H1, P3, L1.
- **Behaviour.** Capture an `eval_example` from every approval (weak), rejection, per-cell correction, disputed-reading resolution, AI-cell overwrite, second approval and sampled re-performance (strong), with inputs by hash and the model, reader and prompt versions; no extra step for anyone. Replay: run a candidate model, reader or prompt on stored inputs and compare with labels; gate: candidate must not do worse than the incumbent on strong labels; under 200 strong examples the verdict is "insufficient: run in shadow".
- **Acceptance.** Each event kind yields exactly one example of the right strength; replay with a scripted better and a scripted worse candidate passes and fails correctly; inputs resolve from the evidence store only; reports are labelled `production`.

### V2 Shadow mode and autonomy ladder
- **Paths.** `desk/quality/shadow.py`, `autonomy.py`. Depends on C1, C3, H1.
- **Behaviour.** On shadow workbooks change sets stop at `shadow`. Match each human change to the shadow proposal for the same document and row key; compare cell by cell after normalisation; store `shadow_comparison`; optionally raise a one-click disagreement question. Autonomy level per workbook and task type with the entry rules of `DESIGN.md` section 5 as configurable defaults; promotion needs the desk owner's action plus the evidence; automatic demotion on an after-the-fact error, unconfirmed drift, or an unreplayed model, reader or prompt change.
- **Acceptance.** A scripted sequence of human entries and proposals yields the expected agreement rate; promotion is refused without the evidence and allowed with it; each demotion trigger demotes; a candidate model can run in shadow beside the incumbent without its proposals reaching anyone.

### V3 Machine mutation tests
- **Paths.** `desk/quality/mutation.py`. Depends on C1, C2.
- **Behaviour.** In the background, copy approved change sets and corrupt them (factor of 10, swapped digits, adjacent row, wrong calendar, wrong counterparty alias, wrong currency, duplicate); run validation, impact analysis and the checker; record which guard caught each; never queue, show or apply a mutant; catch rate per kind and workbook; workbooks below the threshold are flagged "weak model" and cannot enter Batch.
- **Acceptance.** On T1 scenarios each mutation kind is generated and the expected guard catches it; a mutant can never reach `waiting_approval` (state-machine test); rates match a hand-computed fixture.

### Q1 Reviewer canaries, sampling, metrics
- **Paths.** `desk/quality/canary.py`, `metrics.py`. Depends on C3, A1.
- **Behaviour.** Plant canaries (1-2% of a queue; never applied); sample 2-5% of auto-applied work for re-performance, 100% of Batch work after any model change; programme metrics of `DESIGN.md` section 5.
- **Acceptance.** An approved canary is not applied and counts as a miss; sampling rates hold over 10,000 simulated items; metrics match a fixture.

### E1 Local end-to-end stack and test
- **Paths.** `office/dev/` (PostgreSQL, Nextcloud, ONLYOFFICE, Keycloak, fake gateway, Desk API and workers, Desk app, a Forge dev server).
- **Acceptance.** Scripted scenarios pass on a Mac: (1) a user creates a desk, attaches a folder and onboards `Purchases.xlsx`; the model is confirmed; (2) an invoice PDF arrives, is read, and a scripted bot proposes a `PO_Lines` row; the impact report shows the `Summary` and `Logistics.xlsx` changes; a test user approves; a new version is written and proven; the audit chain verifies; (3) a factor-of-ten proposal is blocked by the model; (4) a human edit between approval and apply leads to a re-base; (5) on a shadow workbook nothing is applied and agreement is reported. This proves plumbing, not accuracy.

### D1 Deployment roles
- **Paths.** `office/deploy/`. Compose files and Ansible roles for the Desk service and app, vLLM pools, LiteLLM, Nextcloud (two app servers, at least four webhook workers), ONLYOFFICE cluster, Keycloak, PostgreSQL with Patroni and pgBackRest, Redis Sentinel, HAProxy, monitoring; NFS mounts and options from the storage plan; variables for internal mirrors.
- **Acceptance.** Idempotent in a local VM test; nothing pulls from a public registry when mirrors are set; a runbook for install, upgrade, backup and restore.

---

## 10. What changed in this plan (revision 3)

- I3 (owner-supplied gold set) is removed and its ID is not reused. G1 is now an evaluation harness without a test set. No package's acceptance depends on company-labelled data.
- New workbook-model packages: T1, W1-W9, R4. X1 is expanded (structure, shared formulas, external links). The old X6 (rules R1-R9 and file card) is replaced by X6 (operation resolver and hygiene), W2 (rule evaluator), W6 (rule miners) and W8 (impact analysis).
- New quality packages: V1 (learning capture and replay), V2 (shadow mode and autonomy ladder), V3 (machine mutation tests).
- New desk packages for the generalised rollout: DK1, DK2, R5. NC1 gains provisioning calls. F7 gains an API endpoint and the unmounted shared store.
- X3 now covers two engines and precedent tracing; P2 gains the ABBYY adapter.
- Hardware purchasing is out of every package; I1 starts when the owner's GPUs exist.

## 11. Infrastructure and go-live (owner's infrastructure)

| ID | Package | Needs | Output and exit test |
|---|---|---|---|
| I1 | Model serving bring-up | The owner's GPU servers; D1 roles; `DESIGN.md` section 8 | vLLM pools and LiteLLM aliases `fast, build, deep, check, vlm, embed, rerank`; `/models` reports context length; throughput per pool measured; no outbound route |
| I2 | Platform and storage | VMs, NAS, AD; `DESIGN.md` sections 9 and 10 | Volumes, exports, snapshot and replication schedules as planned; Nextcloud Enterprise, ONLYOFFICE Enterprise cluster, Keycloak with AD, PostgreSQL, Redis, webhook workers, ClamAV, mirrors; any false storage assumption reported with the fallback taken |
| I4 | Editor check | I2 | ONLYOFFICE on the T0 and T1 fixtures and the first onboarded workbooks: what renders, what does not (RTL, digits, Jalali and Hijri); feeds the per-workbook compatibility note. Collabora is evaluated only if a blocking defect is found |
| I5 | Readers | I1, P2, P3, G1 | ABBYY installed; all four readers running; public benchmark and round-trip results recorded with their data kind; reader-agreement dashboard live |
| I6 | Harness and brain test | I1, F1-F4, F10 | GLM-5.3-Flash against DeepSeek V4.1 Flash on both provider paths, on synthetic and public tasks; pass at 98% schema-valid tool calls and 90% of runs without harness failure; tokens per task recorded. If no path passes, start F11 |
| I7 | Engines in production | I2, X3, X5, W9 | LibreOffice and Aspose.Cells workers; self-test and engine-disagreement rates per onboarded workbook on a dashboard |
| I8 | First rollout go-live | E1 green; I1, I2, I5-I7, I9; F6-F9 | Forge instance registered; desk creation open to all users; every onboarded workbook starts in Shadow; the owner's own desk first |
| I9 | Backup, restore, monitoring | I2 | Backup tiers of the storage plan; a restore test with hash comparison; alerts for queue age, GPU use, proof failures, engine disagreement, audit verification, volumes above 70% |

**Contingent package F11 (only if I6 fails on both paths).** Extend Forge's own chat loop (`runTurn` in `server/src/chatlane.ts`) to run background work with the Desk tools, and rerun I6.

**Deferred to stage 2.** Forge operator sign-in (`server/src/websession.ts`); Talk bridge; container-runtime setting for stronger isolation (`server/src/machine.ts`, line 286); Ceph RGW unless a storage trigger fires; keyword and semantic search; Superset; book-to-book and bank-statement checks; Nextcloud sidebar tab; formula and structure changes by AI.

## 12. Order of work

1. **Day 1.** P00, T0 and T1 in parallel. I2 starts.
2. **Wave 1.** 25 packages in parallel: N1-N3, X1-X3, W1, W2, P1, S1-S3, L1, NC1, R0, G1, F1-F9.
3. **Waves 2-7** as the map shows. Critical path: X1 and W1, then W3 and W4, then W6 and W8, then C1 and W9, then C3, then C4, then E1.
4. **When GPUs are available.** I1, then I5 and I6.
5. **Go-live (I8)** needs E1 green and I1, I2, I5, I6, I7, I9 done.

**Finishable on a Mac before any server exists:** all of waves 0-7 except running D1. **Not possible before production use:** any accuracy figure on the company's files; those come from shadow mode, replay, and mutation and canary rates after go-live.

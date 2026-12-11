# Forge Office: digital employees for Excel and document work, fully on-prem

Final design, revision 3, 12 December 2026. For the owner and the IT team. It replaces `design-v1.md`, reconciles it with `research.md` (both in this folder), and applies the owner's answers of 12 December. The engineering plan is in `PLAN.md`.

**Basis.** Statements about Forge are read from the code in this repository (`server/src`). Statements about third-party products and models come from the research report's web checks on 12 December 2026. What is still unconfirmed is listed in section 16. The SynapAI vault could not be consulted (Obsidian was not running).

**Fixed constraints.** Dubai company. Data and models fully on-prem, no cloud service of any kind. Persian, Arabic and English are all first-class. The first rollout serves the owner and many users across departments; the whole company follows. The owner provides the GPUs and any licence needed, and will not supply a curated test set or annotators. Legal and compliance analysis is out of scope.

---

## 1. Decision summary

1. **Adopt a file platform; do not build one.** Nextcloud Enterprise is the shared library for people and AI employees. ONLYOFFICE Docs Enterprise is the browser editor. Keycloak federates Active Directory for single sign-on.
2. **Forge is the AI-employee layer and nothing else.** Bots, teams, runs, schedules, triggers, goals, memory, skills, kill switch. Staff never log into Forge.
3. **Build one service, the Desk service.** Deterministic code between the AI employees and the library. It owns the workbook models, document reading with citations, the trusted workbook engine, change sets, findings, decisions, the audit chain, and the web app people use.
4. **Every workbook has a model, and every change is checked against all of it.** On onboarding, the Desk service discovers a workbook's tables, columns, keys, links between sheets and between workbooks, its full formula dependency graph, and the rules its data and formulas obey. A person confirms the model once. From then on every proposed change is recalculated through every dependent formula and re-checked against every rule, across all sheets and linked files, before anyone is asked to approve it. This is the main guard.
5. **AI employees never write to the library.** They read copies and submit *change sets*: lists of operations with evidence. The Desk service validates, runs the impact analysis, gets a second opinion from a model of another family, routes to a person by risk tier, applies under a lock, proves the result, and records it.
6. **Quality is measured in production, not on a supplied test set.** Guards that need no labelled data (the workbook model, self-consistency, a checker of another model family, planted errors), plus an evaluation set that grows by itself from every approval, rejection, correction and human edit, plus shadow mode before any autonomy.
7. **Generic from day one.** Any team can create a desk on its own folders; any workbook can be onboarded without IT. Autonomy is earned per workbook and task type from measured agreement.
8. **Best component regardless of licence cost.** Enterprise editions of Nextcloud and ONLYOFFICE, Aspose.Cells as a second calculation engine, ABBYY FineReader Engine as the classic OCR reader.
9. **Models are open-weight, served by vLLM behind a LiteLLM gateway** on the GPUs the owner provides. Section 8 states what the models need. Open models that fit on a few GPUs score about half of the best cloud models on agent benchmarks, so most work is done by code and by one-shot, schema-constrained model steps; agentic runs handle exceptions.

---

## 2. Architecture

```
PEOPLE   browser, desktop sync client, Excel; Persian / Arabic / English
   |  single sign-on: Keycloak <-> Active Directory
   v
LIBRARY (adopt)   Nextcloud Enterprise: team folders, per-folder ACLs, versions, locks, webhooks, notifications
   |-- Editor:    ONLYOFFICE Docs Enterprise, clustered (own hardened service)
   '-- Storage:   NAS over NFS (section 9)
   |
   |  file events (webhook + 10-minute sweep)       WebDAV/OCS: read account and applier account per desk
   v
DESK SERVICE (build; Python, PostgreSQL)
   |-- Desks: self-service creation, members, approvers, attached folders
   |-- Workbook models: tables, columns, keys, links, formula dependency graph, rules; versions; drift
   |-- Reader: PDF text-layer gate, independent readers, normalisation, citations (page + box)
   |-- Workbook engine: read, fingerprint, surgical patch, recalculate (two engines), cell diff, proof
   |-- Change sets: propose -> validate -> impact analysis -> check (other model family) -> tier
   |                -> approve -> apply -> prove -> revert
   |-- Ledger: reconciliations, findings, decisions inbox
   |-- Quality: shadow mode, autonomy ladder, planted errors, learning capture, replay
   |-- Audit chain: append-only, hash-linked, signed checkpoints to write-once storage
   |-- Desk app (web, SSO): decisions, cell diff + source evidence, workbook model, findings, timelines
   '-- MCP server for bots: search, check out copies, read the model, preview, propose. No write tool
   ^                                         |
   | MCP tools (Forge Connections)           | one batched event per desk -> Forge trigger
   |                                         v
AI EMPLOYEES (extend)   Forge instances: one team per desk (Desk Manager, Intake Clerk, Bookkeeper,
   |                    Reconciler, Archivist). Containers have no internet and no library credentials
   v
MODEL GATEWAY (adopt)   LiteLLM (2 replicas): aliases fast / build / deep / check / vlm / embed / rerank
   v
MODEL SERVING (adopt)   vLLM pools on the owner's GPU servers (section 8)
OPERATIONS              Prometheus, Grafana, Loki, IT's SIEM; Superset for business dashboards (stage 2)
```

**One change, end to end.**

1. A supplier invoice PDF lands in a desk's `Inbox`. Nextcloud posts a file event; a sweep every 10 minutes catches anything missed.
2. The Desk service reads the PDF with independent readers, normalises digits, dates and amounts, checks the document's own arithmetic, and stores each field with its page and bounding box.
3. The Bookkeeper reads the purchase register's model (which table, which key, which columns are inputs), and submits a change set: append one row to `PO_Lines`, with a citation for every value.
4. The Desk service applies the operations to a copy, recalculates every dependent formula in every sheet and linked workbook, re-checks every rule in the model, and asks the checker model for an independent verdict from the source evidence.
5. The approver sees the cell diff, every total that moved (in this and linked files), the rules checked, and the PDF region outlined.
6. On approval the service confirms the file is unchanged and not open, takes a lock, writes a new version, proves that only the planned cells differ, and unlocks.
7. The audit chain records who proposed, what evidence, which model, who approved, and the before and after hashes. The approval itself becomes a labelled example in the evaluation set.

---

## 3. The workbook model

The owner's requirement: a file with purchases, logistics and more has a base structure, relations between columns, formulas, and links between sheets; the service should define each file with its structure so that a change is checked against every formula and everything together. The workbook model is that definition. It is discovered automatically, confirmed by a person, versioned as the workbook evolves, and enforced on every change.

### 3.1 What the model contains

| Layer | Content | How it is discovered |
|---|---|---|
| Tables | Every table region per sheet: Excel table objects and inferred regions; header rows (multi-row, merged, bilingual); totals rows; sections | Table parts in the file; contiguous-region and header detection on cell types and styles |
| Columns | Type (text, integer, amount with currency and unit, date with calendar, identifier with checksum rule, status, formula); input or calculated; required or optional | Value profiling with the normalisation library; a column whose cells share one relative formula is calculated |
| Keys | Columns or column combinations that identify a row | Uniqueness and stability across versions |
| Links between tables | Lookups and foreign keys between sheets and between workbooks | From formulas (`VLOOKUP`, `XLOOKUP`, `INDEX/MATCH`, `SUMIFS` criteria); from data-validation lists; from data (values of one column contained in a key column elsewhere) |
| Formula dependency graph | For every formula: the cells, ranges, other sheets, defined names, structured references (`Table[Column]`), 3D references and external workbooks it reads; and the reverse, everything that depends on a cell | A formula parser and reference resolver built for this; verified against LibreOffice's and Aspose.Cells' own precedent tracing |
| Rules (invariants) | Statements the workbook obeys, each machine-checkable | Mined from formulas, data and version history (next table) |
| Locale | Digit set, calendar, currency and unit per column; sheet direction | Profiling |

**Rules the service looks for:**

| Kind | Example | Source |
|---|---|---|
| Row arithmetic | quantity x unit price = amount; amount in AED = foreign amount x rate | Numeric fit over rows, or the column's formula |
| Totals and coverage | A total equals the sum of its rows, and its range covers every row including new ones | Formulas |
| Running balance | balance = previous balance + in - out | Numeric fit, even where balances are typed values |
| Cross-sheet equality | Purchases per supplier equal the supplier sheet's total; a summary cell equals a detail total | Formulas and numeric fit |
| Check cells | Cells that compare two totals and must be zero | Formulas, names, labels |
| Formula uniformity | Every row of a calculated column carries the same relative formula | Formulas |
| Uniqueness and sequence | Invoice numbers unique; PO numbers increasing; no gaps | Data |
| Referential integrity | Every supplier code in `PO_Lines` exists in `Suppliers` | Links |
| Date order | order date <= ship date <= delivery date | Data |
| Status domain and transitions | Status is one of a fixed set; `Ordered -> Shipped -> Delivered`, never backwards | Data, and the workbook's version history in Nextcloud |
| Unit and currency consistency | One currency per column, or a currency column that selects the rate | Data |
| Required fields | A row with an amount has a date and a counterparty | Data |

Each rule carries its support (rows where it holds out of rows tested), its exceptions, its source, and a status: inferred, confirmed, rejected or waived.

**What cannot be resolved is stated, never guessed.** `INDIRECT`, `OFFSET`, macros, add-in functions and missing linked files are recorded as "dynamic or unresolved"; any change that could reach them is raised to the highest tier.

### 3.2 Onboarding a workbook

1. Anyone on a desk selects a workbook and presses Onboard. No IT step.
2. The service discovers the model (minutes for a large file) and runs a self-test of the engine on a copy: a no-op patch and a reversible patch must pass the proof, and both calculation engines must open and recalculate the file. A workbook that fails is marked read-only for AI, with the reason.
3. The person sees the model in plain language, in their language: tables, columns, links drawn as a diagram, and rules with support ("In sheet خرید, مبلغ = تعداد x قیمت واحد holds in 1,204 of 1,210 rows; 6 exceptions"). They confirm, reject or edit each item, or confirm all above a support threshold in one action.
4. Exceptions to rules are listed as findings. Onboarding therefore reports existing errors in the workbook before any AI work starts.
5. The workbook also gets a compatibility note for the browser editor (pivots, slicers, macros, Jalali formats, features the editor does not support), so people know when to use desktop Excel.

### 3.3 Enforcement and impact analysis

For every change set, before anyone is asked to approve:

- **Addressing by meaning.** Bots address rows by table and key (`update_row(table, key, values)`, `append_rows(table, rows)`), and the service resolves cells from the model. This removes the commonest failure on SpreadsheetBench 2, writing to the wrong place.
- **Full recalculation.** The proposed version is recalculated by two engines (LibreOffice and Aspose.Cells) together with every linked workbook that reads it. Every dependent formula gets a before and an after value.
- **Every rule re-checked** in the workbook and in linked workbooks, not only those near the change. Results are split into held, newly violated, newly satisfied, and violations that existed before the change.
- **Formula integrity.** No formula replaced by a constant; calculated columns still uniform; aggregation ranges cover appended rows; no formula now points at an empty or removed area; no new error value anywhere.
- **Impact report.** Direct cells; dependent formulas by sheet and workbook; values that moved; rules checked; anything unresolved. The approver sees this report, not just the edited cells.

A confirmed rule that a change would break blocks the change. An inferred, unconfirmed rule with at least 99% support raises the change to two approvers and is shown as a warning. Engines that disagree on a value send that cell to a person.

### 3.4 The model evolves with the workbook

- Each model version is tied to a workbook version. A change set is validated against the model of its base version.
- When a person changes the structure (a new column, a moved table, an edited formula, a new sheet), the service re-discovers, computes the model difference, and asks the desk owner to accept the new model version. Until then, AI writes to the affected table are held.
- Adding rows changes no model. Rule support is updated continuously; a rule whose support falls is flagged.
- Model changes are audited like data changes.

---

## 4. Safety model for edits

**Rule 1: bots have no write path.** A Forge bot can search, check out a read-only copy into its container, read the workbook model, preview a change with its impact report, and propose a change set. Team containers hold no library credentials. The MCP server exposes no write, delete or share tool.

**Rule 2: a change set is a list of operations, not a file.** Operations against a specific file version:

- `update_row(table, key, values)` and `set_cell(sheet, cell, value)` on input cells only;
- `append_rows(table, rows)`; the engine extends the table and fills calculated columns down;
- file operations: `add_file` (new reports are new files), `move`, `rename`, `tag`.

Not available in the first rollout: inserting or deleting rows mid-sheet, changing or adding formulas in existing books, restructuring sheets, deleting anything. A change set may span several files; it locks all of them, aborts if any moved, and rolls back by restoring pre-images.

**Rule 3: one trusted engine applies operations.** The surgical patcher edits only the target cell elements inside the workbook package and copies every other part byte for byte: charts, pivots, images, conditional formats, macros, RTL sheet views. openpyxl, LibreOffice, ONLYOFFICE and Aspose.Cells all rebuild the whole file when they save, so none of them is ever the saver.

**Rule 4: the service re-checks everything itself.**

| Step | What it does | Blocks on |
|---|---|---|
| Fingerprint | Hash of every part in the package; per-sheet counts of cells, formulas, errors, merges, validations, formats, tables, names, charts, pivots | - |
| Patch | Surgical patcher on a copy | An operation outside input cells |
| Proof | Differing cells equal the operations; every formula text unchanged; every untouched part identical; counts match | Any mismatch |
| Impact analysis | Section 3.3: two-engine recalculation of all dependents in all linked files; every rule re-checked; formula integrity | A confirmed rule broken; a new error value |
| Hygiene rules | Protection unchanged; no new external links, macros or functions that can send data out (`IMAGE`, `WEBSERVICE`, `HYPERLINK`); defined names intact | Any failure |
| Evidence | Every new value carries a citation (document hash, page, box, value as written) or an explicit human instruction | Missing evidence |
| Checker | A model of a different family re-derives the values from the source, without the maker's reasoning | Disagreement raises the tier |

Cached values of formula cells are refreshed from the recalculated copy so previews do not show stale totals; where the engines could not compute a cell, its cached value is removed.

**Rule 5: risk tiers decide the human part.**

| Tier | Covers | Approval |
|---|---|---|
| T0 | Filing, tags, moves within a folder class; reversible | Applied, then sampled |
| T1 | New entries below M1 with source match and checker agreement, on workbooks that earned it (section 5) | Batch review |
| T2 | Everything else | One approver |
| T3 | Values at or above M2, closed periods, bulk changes above N, any checker disagreement, any warning from an unconfirmed rule, anything unresolved in the impact report | Two approvers, key figure typed |

Thresholds are set per desk by its owner. Until they are, the service derives them from the workbook: M2 defaults to the 95th percentile of the column's history, N to 50 cells. The server enforces that the approver is neither the maker nor the person on whose behalf the bot acted. A desk with one person runs in single-approver mode, and every record says so.

**Rule 6: people and bots share files without collisions.** At check-out the service records the file's ETag and hash. At apply time: idle and unchanged, it locks, writes with `If-Match`, verifies, unlocks. Open in an editor: it never forces; it notifies the person and waits. Changed since proposal: operations whose rows are untouched are re-based and the full impact analysis is rerun; the rest return to the maker or become a decision. Desktop Excel through the sync client is handled by the same check.

**Rule 7: everything is undoable and recorded.** Pre-images are kept by hash in the evidence store. A revert is a new, approved change set that restores them. Edits by people are captured too: each is diffed against the prior version, checked against the model (a person who breaks a rule gets a finding, not a block), and recorded.

**Rule 8: document text is untrusted.** Extraction steps have no tools, bots can only propose, containers have no outbound route, and data-leaking formulas are blocked.

**Rule 9: review is designed against rubber-stamping.** Evidence beside the change; typed confirmation for T3; planted errors with the catch rate tracked; a cap on queue load per approver.

**Audit.** An append-only PostgreSQL table: insert-only role, triggers that reject updates and deletes, each entry carrying the previous entry's hash. A signed checkpoint every 15 minutes is copied to write-once storage and verified nightly. Nextcloud's audit log and Forge's audit log stay separate, and all three ship to IT's SIEM.

---

## 5. Quality without a test set

No curated test set will be supplied, so nothing in this design waits for one. Quality rests on guards that need no labels, and on measurements taken from normal use.

**Guards that need no labelled data.**

| Guard | What it catches |
|---|---|
| Workbook model (section 3) | Wrong place, wrong type, broken totals, broken links, broken formulas, in any sheet or linked file |
| Self-consistency | Readers that disagree; a document whose lines do not sum; an identifier that fails its checksum; two calculation engines that disagree |
| Checker of another model family | Values that do not match the source, judged without the maker's reasoning |
| Machine mutation tests | Copies of real approved change sets are deliberately corrupted (factor of 10, swapped digits, adjacent row, wrong calendar, wrong counterparty, wrong currency, duplicate) and run through the checks in the background. They are never queued or applied. The share caught, per kind and per workbook, measures the checks themselves |
| Reviewer canaries | 1-2% of an approver's queue is a planted error; an approved canary is never applied and counts as a miss |

**An evaluation set that grows by itself.** Every decision made in normal use is captured without extra work for anyone:

| Event | Label it yields |
|---|---|
| Approval, later uncorrected | Weak: the proposal was acceptable |
| Rejection, or per-cell correction | Strong: the right value |
| A person resolving a disputed reading | Strong: which reader was right |
| A person editing a cell an AI wrote | Strong: an error found after the fact |
| Second approver or sampled re-performance | Strong |
| Finding ruled "not a problem" | A rule to relax |

Examples keep their inputs (document hash and page, workbook version, model version), so a candidate model, reader or prompt can be **replayed** against them. No change goes live if it does worse than the incumbent on the strong-label set; where fewer than 200 strong examples exist, the candidate first runs in shadow beside the incumbent for two weeks.

**Shadow mode before any autonomy.** For a newly onboarded workbook, AI employees propose and nothing is applied; people keep working as before. The service matches what the person actually entered (captured from their edit) with what the AI proposed for the same document and row, and reports agreement. Disagreements can be shown to the person as a one-click question ("the AI read 48,500,000; you entered 43,500,000"), which is optional and sometimes catches a human error.

**The autonomy ladder**, per workbook and task type:

| Level | Meaning | To enter (defaults; a desk owner may tighten) |
|---|---|---|
| Shadow | Propose only; measure agreement | Default for every onboarded workbook |
| Assisted | Every change approved by a person (T2, T3) | Model confirmed; the desk owner may start here at any time, since a person approves everything |
| Batch | T1 batch review for routine entries | At least 50 shadow items with 95% of values equal to what people entered; then 500 approved values with 99.5% unchanged; no after-the-fact error above materiality in four weeks; canary catch at least 95% on the desk; mutation catch at least 95% on the workbook |
| Auto | T0-style apply with 2-5% sampling | As Batch, sustained for eight weeks, and switched on by the desk owner |

Demotion is automatic on any after-the-fact error, unconfirmed model drift, or a model, reader or prompt change that has not passed replay.

**Choosing models and readers.** The first picks (section 8) come from public benchmarks and a harness test on synthetic tasks and public spreadsheet tasks, which measure tool-call validity and harness stability, not accuracy on this company's files. After that, choices follow production measurements: reader agreement and dispute outcomes, shadow agreement, replay, mutation and canary catch rates. A synthetic round-trip suite (documents rendered from known values in the three languages, then read back) serves as a regression test only and is never reported as accuracy.

**Programme metrics.** Shadow agreement; straight-through and override rates; where errors were caught (model rules, self-consistency, checker, person, after the fact); mutation and canary catch rates; approval time, including the share approved in under a few seconds; checker disagreement; unreconciled ageing; tokens and GPU-seconds per task. Errors found after the fact are the true quality signal.

---

## 6. Persian, Arabic and English

**Never trust a PDF text layer on its own.** Persian and Arabic text layers fail in predictable ways: visual-order glyphs, presentation forms, missing character maps. A gate per page decides whether to trust it. For financial documents OCR always runs and is cross-checked against the text layer.

**Independent readers; a number must earn its place.**

| Reader | Kind | Role |
|---|---|---|
| A: PaddleOCR-VL-1.5 | Layout and text model | Words, tables, boxes |
| B: Qwen3-VL | Vision-language model | Fields and rows as JSON under a schema |
| C: ABBYY FineReader Engine with Arabic and Farsi | Commercial classic OCR on CPU | Third independent read with word boxes; tie-breaker on disputed digits |
| D: Tesseract `fas`/`ara` | Open classic OCR | Extra vote on disputed crops; fallback |

A value is accepted only when two independent readers agree after normalisation and the arithmetic and checksum gates pass. Otherwise the classic readers re-read the crop; if still unresolved, a person decides, looking at the cropped region. A model's own confidence score is ignored.

**Normalisation** (one library, used by every step; the original string is always kept):

| Topic | Rule |
|---|---|
| Digits | Persian (U+06F0-06F9) and Arabic-Indic (U+0660-0669) map to ASCII in numeric and date fields only. A token mixing digit sets is flagged |
| Separators | `٬` `,` `،` are thousands; `٫` `.` are decimal; `/` is a decimal mark in Persian amounts and a date separator elsewhere, decided by field type and flagged when ambiguous |
| Negatives | Parentheses and trailing minus |
| Currency and units | Always explicit: AED, IRR, with Toman as a display unit of 10 Rial; header multipliers applied and recorded |
| Calendars | Detect before converting: Jalali, Hijri (Umm al-Qura) or Gregorian (day/month/year). Ambiguous 13xx-14xx years are flagged, never guessed. Jalali by the 33-year rule. Store ISO Gregorian plus the original string and detected calendar |
| Letters | Normalise only in search and match keys, per detected language (Persian ی ک, Arabic ي ك). Stored values never change. The half-space is kept; direction-control characters are stripped from numbers |
| Identifiers | IBAN mod-97 (UAE, Iranian Sheba), Luhn for cards, Iranian national ID check digit. UAE tax registration number: format only |
| Names | Alias table per desk (Persian, Arabic and Latin spellings of one counterparty), confirmed by people. Identifiers, not names, are the join keys |
| Tables | Columns matched by header text, not position; RTL tables mirrored |
| Arithmetic | Quantity x price = line total; lines + VAT (5% in the UAE) = total; running balances hold. On bilingual invoices both versions of a field must agree |

**Inside workbooks.** Headers in any of the three languages are discovered as they are; the model records each column's digit set, calendar and currency. RTL is a per-sheet flag the patcher never touches. Dates stay as stored; bots may add Jalali or Hijri helper columns as text. The diff shows "looks identical, different characters" changes distinctly (Arabic ي versus Persian ی, digits stored as text), because those silently break lookups; the model flags lookup keys that mix them.

**Interfaces.** The Desk app ships in English, Persian and Arabic with full RTL layout and a bundled Persian/Arabic font, following the user's Nextcloud language. Rules and impact reports are written in the user's language with the workbook's own header names. Every date is shown in its source calendar and in ISO Gregorian; every amount as written and as parsed. Tool names, schemas and system prompts stay in English, because tool-calling accuracy drops 5-10% under Arabic prompts.

**No web office engine has verified Jalali display, and ONLYOFFICE's RTL sheets have rough edges.** The per-workbook compatibility note tells people when to use desktop Excel, which stays fully supported.

---

## 7. Desks, people and AI employees

**A desk** is a team's unit of work: its attached folders, its members and approvers, its onboarded workbooks, its AI team, its settings. Desks are self-service.

- **Creating a desk.** Any signed-in person creates a desk in the Desk app, names its owner, approvers and second approvers (people or AD groups), and either gets a new team folder or attaches a folder they manage. The service creates the folder layout, the desk's two library accounts with their ACLs, and the desk's AI team in Forge. IT sees a list of desks and can set quotas; it is not in the path.
- **Attached folders.** A desk works only inside folders attached to it. A folder elsewhere is attached by sharing it with the desk; any `.xlsx` or `.xlsm` in an attached folder can be onboarded.
- **Roles.** Owner (settings, model confirmation, autonomy level), approver, second approver, member (sees activity, asks the AI team), AI supervisor (defaults to the owner).
- **Library accounts.** Per desk, one read account used for all AI reading and one applier account that writes, only at apply time, only for approved change sets. The Desk service holds both; Forge and its containers hold none. The AI employee's name is on the change record and the version label.
- **Folder layout for new desks** (attached existing folders keep their own): `Inbox/`, `Documents/<year>/<month>/` (immutable once filed), `Books/`, `Reports/`, `Archive/`. Nothing is ever deleted by a bot.

**The AI team** (a Forge team holds at most five bots: `MAX_GROUP_BOTS` in `agents.ts`):

| Employee | Owns | Mostly runs as |
|---|---|---|
| Desk Manager (lead) | Talking to people, the plan, the daily report, exceptions | Forge runs, `build` tier |
| Intake Clerk | Classify, name, file and read incoming documents | Pipeline steps in the Desk service |
| Bookkeeper | Turning facts into proposed book changes | Pipeline steps; Forge run for odd cases |
| Reconciler | Declared checks, findings | Deterministic matching; Forge run for leftovers |
| Archivist | Folder rules, duplicates, naming | Deterministic code, `fast` tier |

The checker is not a Forge bot; it is a function of the Desk service on a different model family.

**Three levels of work:**

| Level | What | Examples |
|---|---|---|
| L0 | Deterministic code | Model discovery, parsing, patching, recalculation, matching, validators, diff |
| L1 | One model call, no tools, output forced into a JSON schema | Classify a document, extract fields, map fields to columns, name a rule in plain language |
| L2 | Agentic Forge run that can only read and propose | Exceptions, investigations, ad-hoc requests, reports, conversation |

The Desk service runs L0 and L1 for the bulk of work. Escalation is small model, then large model, then a person. The system never silently falls back to a weaker model on a financial edit; it queues.

**How work starts.** File events reach the Desk service, which queues items and runs L0/L1 itself. When items need an agent it posts one batched event per desk to a Forge trigger (`deliver` in `triggers.ts`: 256 KB per body, at most 120 events an hour, so the event says "12 items need attention" and the run pulls them). Forge schedules run daily reconciliation and month-end; the Desk service computes Jalali and Hijri month boundaries. Standing goals track numbers the Desk service measures. Heartbeat stays off.

**Forge instances.** The Desk service keeps a registry of Forge instances and places each desk's team on one. The first rollout starts with one shared instance and adds instances by load, or one per department where bot memory must not be shared. Desk teams do not mount Forge's shared personal memory store, so nothing leaks between desks on one instance. Settings: `talk: "lead"`, YOLO off, solo runs per employee, web search off, nightly practice off, lowered step cap.

**Forge on local models.** Background runs use the Claude Code harness, which Anthropic does not support on non-Claude models, so it is tested before anything depends on it.

- **Path.** Forge's Anthropic-compatible provider points at LiteLLM, which reaches vLLM's native `/v1/messages` endpoint. The fallback is Forge's own OpenAI translation. Both are tested; the measured winner becomes the default, and a tie goes to the OpenAI path because Forge controls that translation.
- **Code changes** (packages F1-F9 in `PLAN.md`): allow a private MCP address; tell the harness the real context window; fallbacks for structured output and token counting on the Anthropic-compatible path; a malformed tool call must not become an empty call; token counts that are right for Persian and Arabic; a per-team compute budget; a desk team preset that can be created through the API; a desk skill; data libraries in the team image.
- **Harness fallback.** If the harness is unreliable on the chosen model, extend Forge's own chat loop (`runTurn` in `chatlane.ts`) to run background work.

Forge's gaps (one operator token, SQLite on one node, containers on the server's own Docker) are acceptable because Forge is off the staff's critical path: if it is down, people keep their files and the Desk service keeps running L0/L1 work. Outbound traffic from AI workers is closed at the network firewall, because the egress allowlist in `egress.ts` is not wired to anything.

---

## 8. Models and what they need

**The honest gap.** On independent agent benchmarks, open models that fit on four GPUs score about half of the best cloud model; one open model (Kimi K3.1 Pro) matches it but needs about 2 TB of GPU memory. No benchmark exists for any of these in Persian or Arabic.

| Role | Gateway alias | Pick | Runner-up |
|---|---|---|---|
| Agent brain (Forge Build) | `build` | GLM-5.3-Flash | DeepSeek V4.1 Flash |
| Deep (exceptions, investigations) | `deep` | Kimi K3.1 Pro where the memory is available; otherwise GLM-5.3-Flash with a larger reasoning budget | - |
| Fast (Forge Fast, routine L1 steps) | `fast` | Qwen4-35B-A3B | Qwen3.8-27B |
| Checker | `check` | Qwen3.8-27B | Gemma 4 mid-size |
| Reader A | (direct) | PaddleOCR-VL-1.5 | dots.ocr |
| Reader B | `vlm` | Qwen3-VL | - |
| Readers C, D | - | ABBYY FineReader Engine; Tesseract | - |
| Embeddings, reranker | `embed`, `rerank` | Qwen3-Embedding-8B + Qwen3-Reranker, compared with BGE-M3 in use | BGE-M3 |

Rules: the checker's model family must differ from the maker's; when the maker was a Qwen model, the check runs on the GLM pool. Run the brain at 8-bit or the vendor's own 4-bit weights, never lower. Pin model, weights hash, quantisation, prompts and skill versions; any change passes replay (section 5) first.

**Requirements for the hardware team.** These are needs, not purchase advice.

| Pool | GPU memory per replica | Notes |
|---|---|---|
| Brain, GLM-5.3-Flash | About 384 GB at vendor 4-bit weights (204 GB of weights plus working memory), or about 560 GB at 8-bit | Spread over 4 cards; tensor-parallel within one server |
| Deep, Kimi K3.1 Pro (optional) | About 2 TB | About 16 cards of 141 GB over two servers |
| Fast | 48 GB minimum, 96 GB for concurrency | One card |
| Checker | 48 GB minimum, 96 GB for concurrency | One card |
| Readers A + B | 96 GB together | One card; add cards by page volume: one reads about 1,500-2,500 pages an hour |
| Embeddings + reranker | 24-48 GB | One card |
| CPU pools | - | ABBYY, Tesseract, LibreOffice, Aspose workers on ordinary servers |

- **Smallest working layout:** about 770 GB over eight 96 GB-class cards: brain 4, fast 1, checker 1, readers 1, embeddings 1. No redundancy; on failure work queues.
- **For 100+ users:** two interactive brain replicas on separate servers plus one batch replica; interactive and batch work use separate pools.
- **Throughput for planning:** roughly 15 agent tasks per GPU-hour on a 96 GB workstation-class card and 50 on an H200-class card, from an assumed task of 25 model calls. This could be wrong by a factor of four; the first rollout measures tokens per task. 100 users with 30 AI employees is estimated at 180 tasks an hour at peak; 1,000 users at 1,400.
- **Per server:** local NVMe for weights (2-3 TB without Kimi), internal network only, Docker with the NVIDIA container toolkit.

**Serving.** vLLM, one process per model; LiteLLM in front with aliases by function, so swapping a model is a gateway change. Each agent session sticks to one replica so the prompt-prefix cache is reused. Tool calls are forced to their schema by constrained decoding. Compose on bare metal; Kubernetes only at the 1,000-user scale.

---

## 9. Storage plan

**Assumptions** (if one is false, the fallback is named): the NAS is an enterprise unit with dual controllers, NFSv4.1, snapshots, and asynchronous replication to a second unit; it can make snapshots immutable or offers a write-once volume; a second storage target exists for backups.

**Volumes and exports.**

| Volume | Holds | Exported to | Protocol |
|---|---|---|---|
| `nc-data` | Nextcloud data directory: team folders and user files | Nextcloud app servers only | NFSv4.1, Kerberos (`krb5p`) where available, otherwise host-restricted on a storage VLAN; `root_squash` |
| `nc-previews` | Thumbnails and previews (can be regenerated) | Nextcloud app servers | NFSv4.1 |
| `desk-evidence` | Content-addressed, write-once: pre-images, proposed files, page images and crops, model snapshots, audit checkpoints | Desk service workers only | NFSv4.1 |
| `pg-backup` | pgBackRest repository | Database servers | NFSv4.1 |
| `forge-backup` | Nightly copies of Forge data directories | Forge servers | NFSv4.1 |
| `models` | Master copy of model weights | GPU servers, read-only | NFSv4.1 |
| `mirrors` | Container images, package mirrors | Mirror server | NFSv4.1 |

Rules: PostgreSQL data lives on local SSD or SAN on the database servers, never on NFS. Scratch space for recalculation and rendering is local disk on the workers. No SMB or other user-facing export of `nc-data`: files changed behind Nextcloud's back escape versions, locks and the index. Legacy shares are mounted read-only into Nextcloud as external storage during migration. The Desk service never reads `nc-data`; it uses WebDAV like any client. File locking uses Redis, not NFS locks.

**Snapshots and replication.**

| Volume | Snapshots | Replication to the second unit |
|---|---|---|
| `nc-data` | Hourly kept 48 hours; daily kept 35 days; weekly kept 13 weeks; monthly kept 13 months | Every 15 minutes |
| `desk-evidence` | Daily kept 35 days; monthly kept without limit; snapshots immutable | Hourly |
| `pg-backup`, `forge-backup` | Daily kept 35 days | Hourly |
| `nc-previews`, `models`, `mirrors` | None | None (re-creatable) |

**Backup tiers.**

1. Nextcloud versions and trash: every version kept at least 400 days; trash 90 days. This is undo for people, not backup.
2. NAS snapshots: fast restore of files and folders.
3. Replica on the second unit: loss of the primary unit. Targets: at most 15 minutes of file data lost, service back within 4 hours.
4. PostgreSQL: three-node cluster; continuous log archiving; weekly full and daily differential backups; point-in-time recovery for 35 days.
5. Independent copy: weekly restic or Kopia backup of `nc-data`, `desk-evidence` and database backups to a separate target under separate credentials, immutable or offline.
6. A restore test every month with hash comparison, recorded.

**Retention.** Evidence and audit records are never deleted in the first rollout; retention becomes a per-desk setting later.

**Capacity** (assumptions to re-compute with real numbers): 20 GB per user of live files; versions add 50%; the evidence store grows by one workbook copy per applied change set and about 1 MB per document page. At 100 users with 2,000 document pages and 500 change sets a day: about 3 TB for `nc-data` and about 1.5 TB a year for evidence. At 1,000 users: about 30 TB and 10-15 TB a year. Provision 10 TB and 5 TB to start, alert at 70% full, review quarterly.

**How the two services use it.** Nextcloud: data directory on `nc-data`, team folders inside it, previews on their own volume, application code local. Desk service: evidence through a small store interface with two back-ends, the write-once directory now and an S3 bucket later, so moving to Ceph is a configuration change plus a copy.

**When Ceph comes in.** Not in the first rollout. Ceph RGW (S3 with versioning and Object Lock) is added on any of these triggers:

- the NAS cannot make the evidence volume or its snapshots immutable: Ceph for the evidence store before the first rollout goes live;
- the NAS has no high availability or replication: Ceph as Nextcloud's primary storage, decided before company-wide migration, because changing primary storage after the data is in is costly;
- `nc-data` passes about 50 TB or 50 million files, or NAS growth is exhausted: the same.

MinIO Community is not an option: it is archived and unpatched since April 2026.

---

## 10. Enterprise architecture

**Identity and permissions.** AD is the source of people and groups. Folder rights are Nextcloud ACLs on team folders. Desk roles are people or AD groups, managed by desk owners. Row-level security in the Desk service keys on desk membership.

**High availability, from the first rollout**, because many people depend on the library from day one: two Nextcloud app servers behind HAProxy with keepalived; PostgreSQL with Patroni on three nodes; Redis Sentinel; ONLYOFFICE Docs Enterprise with the Cluster add-on; two Keycloak nodes; Desk API stateless on two servers with a worker pool; Forge instances on VMs the hypervisor restarts (interrupted runs are re-queued).

**Network zones.** Staff zone to the platform. Platform to storage and database. AI worker zone (Forge servers and their containers) reaches only LiteLLM and the Desk service: no internet, no storage, no Nextcloud. GPU servers reach nothing outbound.

**Nextcloud specifics.** File webhooks are delivered by background jobs on a 5-minute timer unless at least four dedicated workers run. Webhooks are not signed, so the receiver checks a shared-secret header. Do not build on Nextcloud Flow (deprecated since version 33). Never install the built-in office server app; run the office engine as its own service.

**Internal mirrors.** Container images, Python, npm and apt packages, model weights and public benchmark data are mirrored inside; nothing pulls from the internet at run time.

---

## 11. Build versus adopt

| Component | Decision | Product | Why | Main risk |
|---|---|---|---|---|
| Shared library | Adopt | Nextcloud Enterprise 35 | Team-folder ACLs, versions, locks, WebDAV/OCS, file webhooks, sync clients, Arabic UI 100%, Persian 87-96% | Release every 16 weeks; patch discipline |
| Browser editor | Adopt | ONLYOFFICE Docs Enterprise 10 with Cluster | Works natively in the xlsx format | RTL rough edges; Jalali display unverified |
| Identity | Adopt | Keycloak federating Active Directory | One login everywhere | Patch hygiene |
| File storage | Adopt | NAS over NFS (section 9) | Plain files, snapshots, replication | Assumptions in section 9 |
| Evidence store | Adopt | Write-once NAS volume; Ceph RGW on a trigger | Needs immutability, not a file system | - |
| Database | Adopt | PostgreSQL (Patroni, pgBackRest), pgvector | One system of record | - |
| Work queue, approval waits | Build small | PostgreSQL tables | An approval that waits days is a row with a status | - |
| Workbook model: discovery, dependency graph, rules, impact analysis | **Build** | In the Desk service | The core feature; no product does it for arbitrary workbooks | Unusual layouts; dynamic references |
| Formula tokeniser | Adopt | openpyxl's tokenizer, under our own reference resolver | Mature for tokenising; resolving is ours | Newer syntax |
| Workbook read | Adopt | python-calamine, openpyxl read-only, defusedxml | openpyxl must never save | - |
| Workbook write | **Build** | Surgical OOXML patcher | Only way to leave untouched content byte-identical | Shared-string and style edge cases |
| Calculation engines | Adopt | LibreOffice headless (pinned) and Aspose.Cells, both on throwaway copies | Two independent engines turn calculation differences into flags; both also trace precedents, which verifies our graph | Differences from Excel |
| Legacy formats | Adopt | Aspose.Cells converts `.xls` and `.xlsb` copies, with consent | Best converter available on-prem | Fidelity claims are the vendor's |
| PDF parsing | Adopt | pypdfium2, qpdf | Permissive licences | - |
| Readers | Adopt + build pipeline | PaddleOCR-VL-1.5, Qwen3-VL, ABBYY FineReader Engine, Tesseract | Four independent reads of two kinds | No benchmark on Persian business documents |
| Model serving, gateway | Adopt | vLLM 0.35, LiteLLM | Tool parsers, constrained decoding, both API formats, aliases | Fast releases |
| AI employee runtime | **Extend** | Forge | Runtime, supervision, scheduling, memory, skills, kill switch exist | Unsupported on non-Claude models |
| Change sets, ledger, quality loop, audit | **Build** | Desk service | The differentiating layer | - |
| Desk app | **Build** | React, AG Grid Community for the diff table, ONLYOFFICE read-only for full context | Evidence-first, RTL, tier-aware | Its quality decides reviewer diligence |
| Search | Adopt (stage 2) | OpenSearch (Persian and Arabic analyzers); pgvector | - | - |
| Dashboards | Adopt (stage 2) | Apache Superset 6.1; Grafana for operations | - | RTL and Jalali unverified |
| Notifications, antivirus | Adopt | Nextcloud Notifications, SMTP; ClamAV | - | - |
| Backup | Adopt | Section 9 | - | Untested restores |
| Deployment | Adopt | Docker Compose + Ansible | Fewest new skills | - |

Rejected: SharePoint Server (its browser editor ends support on 31 December 2026); Seafile (no outbound file events); a document-management system; lakeFS; Temporal; Univer, Handsontable, SpreadJS; Nextcloud's own AI apps for the digital employees.

---

## 12. Rollout

**Stage 0: foundations (weeks 0-6).**

- Build everything that needs no GPU (`PLAN.md` waves 0-3). Bring up the platform with the storage plan. Bring up model serving when the GPUs are in place.
- Harness test on synthetic tasks and public spreadsheet tasks, on both provider paths.
- **Exit criteria:** the patcher and proof pass on every synthetic fixture; model discovery and impact analysis pass on the purchases/logistics fixture; the harness reaches at least 98% schema-valid tool calls and at least 90% of runs free of harness failure on one path; platform high-availability and restore tests pass.

**Stage 1: first rollout (months 2-5).**

- The owner and users across departments. Self-service desks; any workbook onboarded; every workbook starts in Shadow and moves to Assisted when its model is confirmed.
- Delivered: Desk service v1 (desks, workbook models, impact analysis, reader pipeline, change sets, checker, tiers, apply, revert, document-to-book reconciliation, findings, decisions, audit chain, human-change capture, quality loop) and the Desk app in three languages.
- Not included: changes appearing live inside an open editor; row inserts, formula authoring and restructuring by AI; in-place edits of `.xls` and `.xlsb`; handwriting; mail-in; chat with AI employees from Nextcloud Talk; semantic search; migrating legacy shares.
- **Exit criteria:** zero proof failures; no error found after the fact in applied work for four consecutive weeks; canary catch at least 95%; machine mutation catch at least 95% on workbooks with confirmed models; at least ten desks created and twenty workbooks onboarded without IT help; shadow agreement reported per workbook; tokens per task measured; a restore test passes.

**Stage 2: scale and harden (months 5-10).**

- Batch and Auto levels for workbooks that earned them. More reconciliation kinds (book to book, bank statements). Keyword search, Superset, Talk bridge, Forge behind SSO, per-team budgets, Ceph if triggered.
- **Exit criteria:** time-to-approve targets met; nightly audit verification clean; disaster-recovery restore passes; replay gate in routine use for model changes.

**Stage 3: company-wide (months 10-24).**

- Migration of legacy shares; all staff; Kubernetes for the GPU tier if scale requires; semantic search; mail-in; formula and structure changes by AI under the model, at the highest tier; database-backed registers for lists many people and bots update all day; connectors to accounting or ERP systems.
- **Exit criteria:** capacity holds at the 95th-percentile peak with one spare replica.

Build effort is a judgement: 3-4 engineers (or the equivalent in coding agents with one reviewing engineer) for about four months to the end of stage 1.

---

## 13. Risks

| # | Risk | Mitigation | What remains |
|---|---|---|---|
| 1 | Open-model quality, especially tool calling and Persian | L0/L1 design, constrained output, workbook model, shadow mode, escalation to people | More decisions reach people than with a frontier model |
| 2 | No labelled test set: quality is known only after use | Label-free guards, shadow mode, mutation tests, self-growing evaluation set, replay gate | The first weeks on each workbook yield measurements, not guarantees; approvals are weak labels |
| 3 | Model discovery gets an unusual workbook wrong | Human confirmation; unresolved parts stated and raised to the highest tier; engine self-test at onboarding; two engines verify the dependency graph | Some workbooks stay read-only for AI or Assisted for good |
| 4 | Reading Persian and Arabic scans; handwriting | Four readers, arithmetic and checksum gates, human queue | A human queue for poor scans; handwriting out of scope |
| 5 | The Claude Code harness on non-Claude models may fail or drift | Stage 0 test, pinned SDK version, Forge's own loop as fallback | Regression test before every upgrade |
| 6 | Editor fidelity, RTL and Jalali display | Per-workbook compatibility note; desktop Excel supported | Some workbooks are Excel-only |
| 7 | Reviewers rubber-stamp | Canaries, typed confirmation, queue caps, sampling | Needs attention from desk owners |
| 8 | People and bots editing the same book | Locks, ETags, re-basing with full impact analysis | Changes queue behind long editing sessions |
| 9 | Calculation engines differ from Excel | Two engines; disagreement goes to a person | Some cells are labelled "not recalculated here" |
| 10 | Self-service sprawl: many desks, uneven quality of confirmation | Quotas, IT's desk list, autonomy only by measurement, never by request | - |
| 11 | Operational surface: a dozen components | Ansible, one platform owner in IT | - |
| 12 | Hidden instructions in documents | No write path, no outbound route, leak-function block, approval per change set | - |
| 13 | Multi-file apply is not atomic | Lock all, abort on any change, compensating restore, recovery routine | - |
| 14 | Storage assumptions false | Fallbacks and Ceph triggers in section 9 | - |

---

## 14. Remaining questions, each with a default so work never blocks

| # | Question | Default |
|---|---|---|
| 1 | Materiality thresholds per desk (M1, M2, bulk limit N) | Derived from each workbook's history until the desk owner sets them (section 4, rule 5) |
| 2 | May anyone create a desk, or only some groups? | Anyone signed in; IT can set quotas and see all desks |
| 3 | May AI employees ever change formulas, insert rows or restructure? | Not until stage 3, then only at the highest tier |
| 4 | `.xls`, `.xlsb`, password-protected and macro workbooks | Convert a copy with consent; patch `.xlsm` without touching macros; protected files become a decision |
| 5 | Which accounting or ERP systems hold the other side of reconciliations? | None until stage 3; files only |
| 6 | Is there an internal time-stamping authority? | No: audit checkpoints are signed with a service key held in IT's vault |
| 7 | Is the memory for a Kimi K3.1 Pro deep tier available? | No: `deep` runs on the brain model |
| 8 | Editor AI and Nextcloud's assistant for people | Off; later through the same gateway |
| 9 | Retention of versions, evidence and audit | Versions 400 days; evidence and audit kept without limit |
| 10 | Which storage assumptions in section 9 are false? | None; IT flags any that are, and the named fallback applies |

---

## 15. What changed

**Revision 3, from the owner's answers (12 December).**

| Topic | Before | Now |
|---|---|---|
| Hardware | Purchase recommendation, prices, HPE chassis | Removed. Section 8 states what each model pool needs, as input for the hardware team |
| Storage | Questions about the NAS and a gate at pilot exit | A concrete plan with stated assumptions, schedules, capacity and Ceph triggers (section 9) |
| Licences | Free editions for the pilot; Aspose after a test; ABBYY only if open readers fail | Enterprise editions from the start; Aspose.Cells as second engine from the start; ABBYY as the classic reader |
| Pilot | One department | First rollout for the owner and many users; self-service desks; any workbook onboarded; high availability from the start |
| Quality | Owner-supplied gold set as the gate | No supplied set. Workbook model, self-consistency, checker, mutation tests, canaries, shadow mode, autonomy ladder, self-growing evaluation set with replay (section 5) |
| Workbook structure | A "file card" confirmed by a person | A first-class workbook model: discovery, links, full dependency graph, mined rules, versioning, impact analysis on every change (section 3) |
| Library accounts | One read-only account per AI employee, one applier per department | One read account and one applier per desk, so desks can be created without account sprawl |
| Forge placement | One instance per department | A registry of instances; shared instance first; desk teams do not mount shared memory |

**Revision 2, reconciling design-v1 with the research report.** Kept from v1: PostgreSQL queue instead of Temporal; operations instead of bot-uploaded files; Forge's own loop as harness fallback. Adopted from research: AG Grid for the diff table; python-calamine and defusedxml for reading; LibreOffice as recalculation engine; risk tiers T0-T3; hash-chained audit with signed checkpoints; the Anthropic-compatible provider path first; named model picks; read-only check-out of copies; multi-file change sets; human-edit capture; canaries. Not adopted: Temporal, Langfuse, per-agent signing keys, lakeFS.

---

## 16. Verified facts, and what is still unverified

**Verified on the web, 12 December 2026:** ONLYOFFICE Docs 10.0 (October 2026); Nextcloud 35.0.4 with team-folder ACLs, lock API and file webhooks (5-minute default delivery); MinIO Community archived; Ceph RGW has versioning and Object Lock; vLLM 0.35 serves an Anthropic-compatible `/v1/messages` endpoint and documents Claude Code against it; openpyxl still at 3.1.5 (June 2024); Office Online Server ends support on 31 December 2026; the UAE tax registration number has no public check-digit algorithm; ABBYY FineReader Engine licenses Arabic and Farsi as add-ons.

**Still unverified:**

1. Model names, sizes, licences and scores on their official model cards (GLM-5.3-Flash, DeepSeek V4.1 Flash, Kimi K3.1 Pro, Qwen4, Qwen3.8, Qwen3-VL, PaddleOCR-VL-1.5).
2. Persian and Arabic quality of every model and reader, including ABBYY against the open readers: no benchmark exists; production measurements decide.
3. Whether the Agent SDK inside Forge behaves like the Claude Code command-line tool against vLLM's Anthropic endpoint, and what that endpoint does with structured-output and token-count requests.
4. The behaviour of the harness's context-window settings; their names are present in the pinned binary.
5. Tokens per task and the prefix-reuse rate, on which GPU needs rest.
6. That LibreOffice and Aspose.Cells expose precedent tracing usable as an independent check of the dependency graph, and their support for newer Excel functions.
7. Whether both engines can recalculate a workbook together with its externally linked workbooks in a sandbox.
8. Whether a Nextcloud version label can be set through the API, and the provisioning calls for team folders and ACLs.
9. Editor fidelity on the company's workbooks; Jalali and Hijri display in any web editor.

---

## 17. Vocabulary

| Term | Meaning |
|---|---|
| Desk | A team's unit of work: attached folders, members and approvers, onboarded workbooks, AI team |
| AI employee | A Forge bot with a role on a desk |
| Book | A workbook maintained over time |
| Document | A source PDF or scan; never altered once filed |
| Workbook model | A workbook's discovered and confirmed structure: tables, columns, keys, links, formula dependency graph, rules |
| Rule (invariant) | A machine-checkable statement the workbook obeys |
| Impact report | For one change set: dependent formulas, values that moved, rules checked, across all sheets and linked files |
| Change set | A proposed bundle of operations with evidence, applied only after its checks and approvals |
| Citation | Where a value came from: document hash, page, box, text as written |
| Finding | A discrepancy found by a rule or a declared check |
| Decision | Something waiting for a person |
| Shadow mode | AI proposes, nothing is applied, agreement with people's own entries is measured |
| Canary | A deliberately wrong change planted in a review queue |
| Mutation test | A deliberately corrupted copy of a real change set run through the checks in the background |
| Replay | Re-running a candidate model, reader or prompt on captured production examples |

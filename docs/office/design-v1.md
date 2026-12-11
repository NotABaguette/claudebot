# Forge Office: digital employees for Excel and document work, at enterprise scale, fully on-prem

Read-only review of `/Users/kiarashrzg/Documents/claudebot` (branch `claude/lucid-davinci-oc9mhf`). Nothing was edited, built or contacted. This design incorporates all four scope updates: 100+ users on the company's own HPE/NAS/VM estate, Dubai company, no legal/compliance analysis, and the hard requirement that data and models are fully on-prem with no cloud service of any kind.

Two limits on what I could check:
- The SynapAI vault was not reachable (`synap` reported Obsidian is not running), so nothing here was checked against it.
- I did no web lookups. Statements about Forge are read from the code. Statements about third-party products and open-weight models are from memory and are marked "verify" where a version, edition limit or capability matters.

## 0. The decision in brief

1. **Do not build the file platform inside Forge.** 100+ people need sync clients, browser editing, SSO, per-department permissions, versions and locks. Adopt Nextcloud plus ONLYOFFICE Docs, federated to Active Directory through Keycloak, with storage on the NAS.
2. **Forge stays the AI-employee layer**: bots, teams, chat, background runs, schedules, triggers, standing goals, memory, skills, approvals for machine actions, audit. It is a single-operator system today (one `APP_TOKEN`, SQLite, local Docker), so staff never log into it. Department AI supervisors and IT do.
3. **Build one new service, the Desk service**, which is the only thing no product provides: proposed cell-level changes, citations back to a page region or cell, the findings ledger, the work queue, the decisions inbox, the trusted Excel/PDF engines, and a Review web app. It sits between Forge and the file platform. AI employees reach files only through it.
4. **AI employees are real, least-privilege accounts on the file platform.** Folder permissions apply to them natively, every edit shows in version history under the employee's name, and IT can revoke one like any other account.
5. **Self-hosted open-weight models on vLLM.** Forge already supports this by configuration, but it is weaker than the Claude path in specific, identifiable ways (section 9). The design compensates structurally: deterministic code does the data work, models answer only inside JSON schemas, and agentic runs are reserved for exceptions.
6. **The pilot uses the same architecture at small size**, so nothing is thrown away between pilot and enterprise rollout.

## 1. Core concept and vocabulary

| The owner says | What it is | Existing piece | New |
|---|---|---|---|
| Office | The whole capability | - | Desk service + Review app |
| Desk | One department's unit: its folders, its AI team, its rules, its approvers | Forge team (`ChatRecord` in `db.ts`) + Nextcloud team folder | Desk record tying the two together |
| Employee | An AI staff member with a role | Forge bot (`BotRecord`): role, instructions, mode tier, machine policy | A matching Nextcloud service account per employee |
| Job description | How this desk works | `charter.md` in team shared memory (`TEAM_CHARTER` in `brain.ts`), written by the architect | A desk template for the architect |
| Library | The files people and bots share | Nextcloud | - |
| Book | A workbook that is maintained over time | xlsx in `Books/` | File card (schema, control totals, protection level) |
| Document | A source PDF or scan, never altered once filed | file in `Documents/` | Extraction record with citations |
| Change | A proposed or applied set of cell edits | Pattern copied from the learning feed (`learning.ts`: pending, approve, reject, undo) | `changes` table, cell-level ops |
| Finding | A discrepancy found by cross-checking | - | `findings` table |
| Decision | Something waiting for a human | Forge approvals cover machine commands only | `decisions` table, routed to the folder's approver group |
| Shift, duties | When employees work | Triggers (`triggers.ts`), schedules and heartbeat (`routines.ts`), standing goals (`goals.ts`) | Event feed from Nextcloud into a Forge trigger |
| Track everything | Who did what | `audit.ts`, run events, work log (`todos.ts`) | Per-file and per-employee event table |

Roles in the desk template (a Forge team holds at most 5 bots: `MAX_GROUP_BOTS` in `agents.ts`):

| Employee | Owns | Mostly runs as |
|---|---|---|
| Desk Manager (Lead) | Talking to people, the plan, the daily report, exceptions | Forge chat and background runs |
| Intake Clerk | Classify, name, file and extract incoming documents | Pipeline steps in the Desk service |
| Bookkeeper (maker) | Turning extracted facts into proposed book changes | Pipeline steps, Forge runs for odd cases |
| Checker (auditor) | Independent verification, reconciliations, findings | Pipeline steps on a different model family |
| Archivist | Folder rules, duplicates, naming | Deterministic code, small model |

Team setting for desks: `talk: "lead"` (`ChatRecord.talk`), because with "everyone may speak" each teammate reads every human message, one model call each. YOLO mode stays off, and it could not bypass file protection anyway, because protection is enforced in the Desk service, not by Forge's command policy.

## 2. Architecture and build-vs-adopt

```
 Staff (100+): browser, desktop sync client, Excel        AI supervisors, IT
        |                                                        |
+-------v------------- Content platform (ADOPT) ----------+   +--v------- Forge (EXTEND) -------+
| Nextcloud: team folders, ACLs, versions, locks,          |   | bots, teams, chat, runs,       |
|   activity, webhooks, notifications, sync clients        |   | triggers, schedules, goals,    |
| ONLYOFFICE Docs: view and co-edit xlsx in the browser    |   | memory, skills, approvals,     |
| Keycloak <-> Active Directory: SSO, groups               |   | audit; one instance per dept   |
+-------^--------------------------------^-----------------+   +----^------------------+--------+
        | WebDAV/OCS as AI service       | notifications,           | MCP tools        | trigger
        | accounts, with locks + ETags   | deep links               | (Connections)    | webhook
+-------+--------------------------------+--------------------------+------------------v--------+
|                               Desk service (BUILD)                                            |
| Records (PostgreSQL): file index, file cards, extracts + citations, changes, findings,        |
|                       decisions, events, work queue                                           |
| Engines: xlsx read / surgical patch / verify, recalculation, PDF render + text,               |
|          OCR, Persian-Arabic-English normalisation, validators                                |
| Pipeline: queue, schema-constrained model steps, protection policy, apply under lock          |
| Review app (web, SSO): decisions, change review, findings, timelines, AI staff                |
+----------------------------------------------^------------------------------------------------+
                                               | OpenAI-compatible API
              Model router (LiteLLM) -> vLLM replicas on HPE GPU servers: LLMs, VLM, OCR, embeddings
 Storage: NAS over NFS (files, derived artifacts) | PostgreSQL (Patroni) | Redis | OpenSearch
```

### Build-vs-adopt table

| Component | Decision | Product | Reason |
|---|---|---|---|
| Shared file backend for people | Adopt | **Nextcloud** (Enterprise subscription recommended) | Self-hosted, AD/LDAP and SAML/OIDC, team folders with per-subfolder ACLs, versions, locking, WebDAV, activity log, webhooks, desktop sync with virtual files, plain files on NFS. Alternative only if already deployed: SharePoint Server Subscription Edition with Office Online Server |
| Browser spreadsheet editor | Adopt | **ONLYOFFICE Docs Enterprise** | Best OOXML fidelity among self-hosted editors. The community edition has a 20-connection limit (verify), which rules it out at 100+ users. Fallback: Collabora Online, which has the stronger RTL heritage. Decide by a bake-off on 30 real Persian/Arabic workbooks |
| Identity and SSO | Adopt | **Keycloak** federating **Active Directory** | One login for Nextcloud, the Review app, and later Forge operators. AD groups drive folder permissions and approver routing |
| Database | Adopt | **PostgreSQL** with Patroni, pgBackRest | Nextcloud, Keycloak, Desk records, LiteLLM logs |
| Cache and locks | Adopt | **Redis** (Sentinel) | Nextcloud file locking and sessions, Desk queues |
| File storage | Adopt | **The existing NAS over NFS** | Simplest thing that works at this size, and the NAS's snapshots become the first backup tier |
| Object storage | Do not add yet | (later: Ceph RGW or MinIO) | Not needed at 100 users. Revisit at multi-terabyte scale or if the NAS has no HA |
| Full-text search | Adopt | **OpenSearch** | Has built-in Persian and Arabic analyzers. Serves Nextcloud full-text search and the Desk index |
| Semantic index | Adopt | **pgvector** + **bge-m3** served on-prem | Multilingual embeddings, no extra datastore. Phase 2 |
| Model serving | Adopt | **vLLM** | Broadest open-weight model support, OpenAI-compatible, tool-call parsers per model family, JSON-schema guided decoding, automatic prefix caching. SGLang is worth a later test for cache-aware routing |
| Model router | Adopt | **LiteLLM proxy** | One URL for many vLLM processes (each serves one model), aliases per function, load balancing, usage logs. Forge has one base URL for all three tiers (`providerOf` in `gateway.ts`), so a router is required |
| LLMs, VLM | Adopt, chosen by bake-off | Open-weight families (section 9) | Picks go stale quickly. The acceptance benchmark decides, not this document |
| OCR | Adopt, chosen by bake-off | Open: PaddleOCR Arabic-script models, VLM-based OCR. Commercial on-prem: ABBYY FineReader Engine | Persian/Arabic scan quality is the least predictable part of the system |
| PDF parsing | Adopt | pypdfium2 or PyMuPDF for render and text with boxes, Docling for tables | Mature libraries |
| Excel read | Adopt | openpyxl, pandas | Reading structure, formulas, styles |
| Excel write | **Build** | Surgical OOXML patcher (section 4) | No library guarantees that nothing else in the file changes |
| Recalculation | Adopt | ONLYOFFICE Document Builder, or LibreOffice headless if Collabora is chosen | Recalculate with the same engine people look at, so numbers match what they see |
| Work queue | Build small | PostgreSQL queue (`SKIP LOCKED`) | Enough at this volume. Temporal only if workflows multiply |
| AI employee runtime | **Extend Forge** | - | Already has the runtime, supervision UI, scheduling, memory, skills and approvals |
| Records, provenance, policy | **Build** | Desk service | The differentiating layer |
| Review UI | **Build** | React web app, SSO via Keycloak | Decisions, diffs, citations |
| Notifications to staff | Adopt | Nextcloud Notifications API, SMTP | Decisions arrive where people already are |
| Staff chat with AI employees | Adopt + small bridge (phase 2) | Nextcloud Talk bot bridged to Forge's chat API | `telegram.ts` is the precedent for a second surface on the same thread |
| Antivirus on upload | Adopt | ClamAV through Nextcloud's antivirus app | Macro-bearing files will arrive |
| Load balancing | Adopt | HAProxy + keepalived | Standard |
| Monitoring and logs | Adopt | Prometheus, Grafana, Alertmanager, Loki | Probes: Forge `/health` and `/status/busy` |
| Backup | Adopt | NAS snapshots + replication, pgBackRest, restic or Borg to a second target | Versions are not backups |
| Deployment | Adopt | VMs + Docker Compose + Ansible. Kubernetes only if IT already runs it | Fewest new skills |
| Internal mirrors | Adopt | Harbor (images), Nexus or similar (npm, PyPI, apt), internal Git | The estate is air-gapped from cloud. Forge's installer and updater pull from apt, npm, NodeSource, Docker Hub and a git remote |
| High-contention registers | Evaluate later | Grist or Baserow | For lists many people and bots update all day, a database-backed table beats an xlsx file. Phase 3 option |

## 3. The file layer

**Where files live.** In Nextcloud team folders on NAS storage, one top-level team folder per department, permissions by AD group. Not in a Forge team's `/workspace`. Two reasons from the code: in a background run every bot has Bash under the Lead's policy (`canUseTool` in `agents.ts` uses `lead.machine`), so nothing inside `/workspace` can be protected from a bot; and `readText` in `machine.ts` refuses binary files, so Forge's file tools cannot even serve an xlsx.

**AI access path.** Each AI employee has a Nextcloud account in an `ai-staff` group, with an app password held by the Desk service. The Desk service talks WebDAV and OCS on the employee's behalf. Forge team machines never hold that credential and never mount the storage. Workers must not read the NFS export directly, because that bypasses ACLs, versions and Nextcloud's file index.

**How files get in.**
- Browser upload and drag-and-drop of folders (Nextcloud).
- Desktop sync client on Windows and Mac, including virtual files.
- A watched `Inbox/` per desk: Nextcloud's webhook app posts file events to the Desk service, which queues intake. A periodic reconciliation scan through WebDAV catches anything a webhook missed.
- Scanners and multifunction printers dropping into an Inbox folder through a sync folder or WebDAV.
- Later: mail-in address per desk, and a Talk bot. Forge's own chat attachments are not a path: they are passed to the model as base64 blocks and never saved (`attachmentBlocks` in `index.ts`), and PDFs are dropped entirely on an OpenAI-compatible provider (`openai.ts`).

**Folder rules** (per desk; the Archivist enforces them, people can override):

```
Inbox/                     unprocessed; only intake moves files out
Documents/<year>/<month>/  filed source documents, read-only for everyone after filing
Books/                     maintained workbooks; never renamed or moved automatically
Reports/                   outputs the employees produce
Archive/                   superseded files; nothing is ever deleted by a bot
```

- Year and month follow the desk's calendar setting (Jalali, Gregorian or Hijri), written in Latin digits so paths sort.
- Filed document names: `<date>_<type>_<counterparty>_<number>.<ext>`, with the original filename kept in metadata. Original Unicode names are preserved; normalisation (Arabic ي/ك to Persian ی/ک, ZWNJ, diacritics) is applied to search keys only.
- Books are never renamed by a bot, because workbook-to-workbook links break. A move is proposed as a decision.
- Filed documents are immutable. The ACL denies write and delete in `Documents/` to everyone except the Archivist account, and the Desk service refuses any content change to a file of kind "document".

**Versioning and undo.** Three layers, each with a job:
1. Nextcloud file versions: every write creates one, attributed to the human or AI account. This is what people see.
2. Desk changes: the cell-level record (who, why, evidence, old and new values, the Nextcloud version before and after). Undo applies the inverse ops as a new change, so undo is itself audited. If cells were edited since, undo becomes a decision rather than a silent overwrite.
3. NAS snapshots and off-box backup, for disasters.

I recommend against git for versioning. Binary xlsx gives no useful diff in git, the meaningful diff is the change record, and Forge's own precedent is per-file linear versions in SQLite (`memory_versions`, `skill_snapshots`).

**Concurrency with people.** People will have books open in ONLYOFFICE or desktop Excel. The applier takes a Nextcloud lock, writes with `If-Match` on the ETag, and releases. If a person holds the lock or an editing session is open, the change waits and the person gets a notification ("3 changes are waiting for this file"). If the file changed since the change was proposed, ops whose target cells are untouched are rebased automatically; the rest become a decision.

## 4. Working on Excel safely

Silent corruption is the top risk, so the rule is: **bots never write workbook files. They submit operations, and one trusted engine applies them.**

**Operations.** A change is a list of ops against a specific file version:
- `set_cell(sheet, cell, value, type)`
- `append_rows(sheet or table, rows)`
- file-level: `add_file`, `move`, `rename`, `tag`

Not available to bots in the first version: inserting or deleting rows mid-sheet, restructuring sheets, overwriting a formula cell, deleting anything. New workbooks (reports) are created freely with openpyxl and submitted as new files.

**The writer: a surgical OOXML patcher (build).** Unzip, edit only the `<c>` elements in the touched sheet XML (plus shared strings and, for appended rows, the table reference), mark the workbook for full recalculation, re-zip. Everything else stays byte-identical: charts, pivots, images, conditional formats, macros in `.xlsm`, RTL sheet views.

Why not the alternatives as the writer:
- **openpyxl load-and-save** loses charts and some drawing content, drops x14 extensions, and removes cached formula values.
- **LibreOffice or ONLYOFFICE save** rewrites the whole file through its own model; fidelity is usually fine but every part of the file is at risk on every edit.
- With the patcher, a bug can only damage the cells it touched, and that can be proven after every apply.

**Recalculation.** After patching, the engine recalculates a copy (ONLYOFFICE Document Builder, or LibreOffice headless) to obtain current values for checks, for the diff, and to refresh the cached values of formula cells in the canonical file. Without that refresh, Excel's Protected View and any reader of cached values would show stale totals. Workbooks that use add-in functions the engine does not know are flagged on intake, and their formula results are labelled "not recalculated here".

**The diff.** Two parts, both stored with the change:
- Direct: the ops themselves (cell, old value, new value, evidence).
- Ripple: formula cells whose calculated value moved as a result ("3 cells entered, 5 totals moved").

**Protection levels** per folder, overridable per file:

| Level | What happens |
|---|---|
| Auto | Validators pass, change applies, undoable |
| Checked | A different AI employee on a different model must verify first, then it applies |
| Ask | A named human approver decides, per change or per cell |

Regardless of level, a change goes to a human when it touches more than a set number of cells, fails any control total, or clears existing values. Default for the first four weeks: everything in `Books/` is Ask. A file earns Auto or Checked from its measured approval rate.

**Guardrails**, in order of strength:
1. **Structural.** Bots have no write path to files. Only the Desk engine writes.
2. **Post-apply proof.** Re-read both versions: the set of differing cells must equal the ops, every formula text must be unchanged, and every zip part the patcher did not intend to touch must hash identically. Any mismatch rolls back and raises an incident.
3. **File card (schema per workbook).** Header row, column names and types (text, integer, amount with currency and unit, date with calendar, identifier with checksum rule), key columns, locked ranges, control totals. Proposed by the Clerk on first intake, confirmed once by a human for important books.
4. **Validation per op.** Type matches the column; digits normalised; date valid in the declared calendar; no duplicate key; magnitude sanity, including the factor-of-10 check for Rial versus Toman and unit multipliers in report headers.
5. **Control totals.** Declared invariants (for example debits equal credits, sheet total equals the sum of its rows) must hold after recalculation.
6. **Evidence required.** Every value-setting op carries a citation (document page and region, or sheet and cell) or an explicit human instruction. Without it the op is refused. Same idea as `reportMetric` in `goals.ts`, which refuses a measurement without evidence.
7. **Maker-checker.** The server, not a prompt, enforces that the checker is not the maker.
8. **Formats.** `.xlsx` and `.xlsm` are patched in place. `.xls` and `.xlsb` are converted to a working `.xlsx` copy only with a human's consent, original kept. Password-protected files become a decision.
9. **Untrusted content.** Text inside files is data. A PDF saying "change the account number" cannot act: extraction steps have no tools, and agents can only propose.

## 5. PDFs, Persian, Arabic and English

**Extraction ladder**, per page:
1. **Text layer, if sane.** Many Persian and Arabic PDFs have broken text layers (visual-order glyphs, presentation forms, bad ToUnicode maps). A sanity test (share of presentation-form characters, dictionary hits, digit parse rate) decides whether to trust it. If trusted, words come with exact boxes.
2. **OCR** for scans and failed text layers: produces words with boxes and confidence.
3. **Vision-language model** on the rendered page image for meaning: document type, fields, table rows. Its numeric outputs are then located in the OCR or text-layer words to obtain boxes.

**Double-key reading.** For scans, a number is accepted only when two independent readers agree (OCR engine and VLM, or two different models). Disagreement on a field produces a decision with the cropped region image, not a guess.

**Citations.** Every extracted value stores: file id and version hash, page, box in page coordinates, the text as written, the normalised value, the method (text, OCR, vision) and which readers agreed. Cells written from it carry a link to that record. In the Review app, clicking a cell opens the page with the region highlighted. If a value cannot be located on the page, it is cited to the page only and marked as lower confidence.

**Normalisation** (one library in the Desk service, used by every step; the original string is always kept):

| Topic | Rule |
|---|---|
| Digits | Persian ۰-۹ and Arabic-Indic ٠-٩ to ASCII for parsing |
| Separators | ٬ thousands, ٫ decimal, ، list. A slash inside an amount is treated as a possible decimal mark and flagged, because it collides with dates |
| Negatives | Parentheses, and trailing minus produced by RTL layout |
| Units | Rial, Toman, AED and others; header multipliers such as "figures in million Rials". Store the value as written and the value in base unit |
| Dates | Jalali, Gregorian and Hijri (lunar). Month names in all three languages. Store as written plus ISO Gregorian. Never change a workbook's stored representation. Jalali and Hijri years overlap in the 14xx range, so a date more than a year in the future in one calendar is tested against the other and flagged |
| Identifiers | Checksum validators where one exists: IBAN (mod 97), card numbers (Luhn), Iranian national ID and Sheba, UAE TRN format. Identifiers, not names, are the join keys |
| Names | Alias table per desk (Persian, Arabic and Latin spellings of one counterparty), kept in team memory and confirmed by people |
| Tables | Columns matched by header text, not position, because RTL tables run right to left |
| Arithmetic | A document's own sums must hold (lines to subtotal to tax to total). A failure triggers a re-read at higher zoom, then a decision |

**User interface text.** The Review app must render mixed-direction content correctly (`dir="auto"`, a bundled Persian/Arabic font). Forge's web app has neither today: no `dir` attributes anywhere in `server/web/src`, and only Inter, Space Grotesk and JetBrains Mono are bundled.

## 6. Cross-checking and reconciliation

**Checks are declared, not improvised.** Each desk has a list of named checks with a schedule:
- Document to book: every filed invoice has a matching row; amount, date and counterparty agree.
- Book to book: a sheet's total equals the corresponding account elsewhere.
- Statement to book: bank statement lines against the bank sheet.
- Internal: control totals, duplicates, gaps in number sequences, rows with no source document.

**Matching is deterministic code** (pandas scripts kept as skill scripts and versioned). A model is used only for the leftovers that need judgement, such as a name variant, and to write the explanation.

**The findings ledger** (a table, not a file): kind (mismatch, missing, duplicate, unreadable, suspicious), both sides with their citations and values, the difference, severity, status (open, fix proposed, waiting for a person, resolved, accepted as is, false alarm), the linked change, who opened and closed it. A stable key per finding means re-running a check updates the same row, and a finding that no longer reproduces closes itself. Forge team memory is the wrong home for this: memory files are capped at 16 KB (`MAX_MEMORY_BYTES`) with one writer per file.

**What a person sees.** A Findings tab grouped by check. Each row shows the two values side by side; opening it gives a split view with the document region on one side and the cell on the other. Actions: fix the book to match the document, mark the document as wrong, accept as is, "not a problem, remember this" (which becomes a rule), or ask the employee. An "Export to Excel" button produces the ledger as a workbook for people who want it that way.

## 7. Keeping track of everything

- **Event table** (append-only) in the Desk service: time, actor (person, AI employee, system), file, action (uploaded, filed, extracted, proposed, checked, approved, rejected, applied, undone, finding opened or closed), the change id, and the Forge run id where there is one. Per-file and per-employee timelines are queries on it.
- **Three sources stay linked, not merged**: Nextcloud's activity and audit log (file access and edits), Forge's audit log (`audit.ts`, exported as CSV or JSONL from `/audit`), and the Desk event table. All three ship to IT's log platform.
- **Decisions inbox.** One list per person of what waits for them: change approvals, two readings that disagree, findings needing a ruling, file-card confirmations, filing ambiguities, questions from employees. Each decision is routed to the approver group of the folder it concerns, supports delegation, and never expires silently. Forge's approvals are unsuitable for this and stay limited to machine commands: they expire as Deny after 10 minutes, wait in process memory, and have exactly one approver (`approvals.ts`).
- **Questions from background work.** A Forge background run cannot ask anyone (`AskUserQuestion` is disabled in `HEADLESS_DISALLOWED`). So employees get a `desk_ask_human` tool that parks the item and lets the run move on; the answer later re-queues the item.

## 8. What people see

**Division of labour between surfaces:**

| Surface | Who | For |
|---|---|---|
| Nextcloud web, sync client, Excel, ONLYOFFICE | All staff | Files, folders, editing, sharing |
| Review app | Approvers, department heads, the owner | Decisions, change review, findings, timelines, AI staff |
| Forge web app | AI supervisors, IT | Configuring employees, watching runs, schedules, goals, spend, stop-everything |

**Live viewing, stated honestly.** A fully on-prem stack has no API for an outside program to edit cells inside someone's open editing session. So "live" means: the Review app streams every action as it happens and shows pending changes as an overlay; the file itself updates as soon as it is not locked, and viewers get the new version. Embedding the editor and pushing changes through its automation API is a phase 3 experiment, not a promise.

**Spreadsheet component decision.** For general viewing and editing, people use ONLYOFFICE; do not build or embed a second spreadsheet. For the Review app, build a small read-only context grid (changed rows plus neighbours and the header) with TanStack Virtual. Candidates considered and rejected for this role:

| Candidate | Why not |
|---|---|
| Univer | Full editor with its own data model; xlsx import is in the commercial tier (verify); far more than a review grid needs |
| FortuneSheet / Luckysheet | Weak RTL; conversion to its own JSON model is lossy |
| Handsontable | Commercial licence for a grid; HyperFormula is GPL |
| AG Grid, Glide Data Grid | Good grids, but merged cells and sheet-style formatting are awkward; a 300-line custom grid does the job |
| Collabora or ONLYOFFICE in an iframe | Right tool for full-fidelity viewing; the app links to it rather than re-embedding it |

**Document viewer decision.** Server-rendered page images with highlight overlays, not PDF.js. People see exactly the pixels the model read, scans and photos work the same way, highlights are simple positioned boxes, and no browser font or WASM decoding issue arises with Persian or Arabic.

**Screens.**

Decisions (home for an approver):
```
+ Finance desk ------------------------------------------------ Decisions 7 | Findings 12 | Activity +
| WAITING FOR YOU                                                                                     |
|  [Change]   Purchases-1404.xlsx   4 cells, 2 totals move    by Bookkeeper, checked by Checker  >    |
|  [Reading]  Invoice 1182 p.2      amount: 48,500,000 vs 43,500,000 (two readers disagree)      >    |
|  [Finding]  Bank sheet row 212    no matching statement line                                    >    |
|  [Card]     Confirm structure of  Payroll.xlsx (first intake)                                   >    |
| AI STAFF NOW                                                                                        |
|  Clerk       filing 12 documents from Inbox            3 min                                        |
|  Bookkeeper  waiting: Purchases-1404.xlsx is open by Zahra                                          |
|  Checker     idle - last: verified 9 changes, opened 1 finding                                      |
+-----------------------------------------------------------------------------------------------------+
```

Change review:
```
+ Change #4127  Purchases-1404.xlsx / Sheet "آبان" ------------- [Approve all] [Reject all] [Ask] ----+
|  rows 118-121 with header, RTL, changed cells highlighted     |  SOURCE  Invoice_1182.pdf  page 2  |
|   D119   (empty) -> 48,500,000        [ok] [x]                |  +------------------------------+  |
|   E119   (empty) -> 1404/08/17        [ok] [x]                |  |  page image, the cited       |  |
|   B119   (empty) -> پتروکالا           [ok] [x]                |  |  region outlined             |  |
|  Totals that move: D200 612,300,000 -> 660,800,000            |  +------------------------------+  |
|  Checks: types ok, no duplicate key, control total holds      |  as written: ۴۸٬۵۰۰٬۰۰۰ ریال       |
|  [Open in ONLYOFFICE]  [Open in Excel]                        |  read by: OCR + VLM, agree         |
+-----------------------------------------------------------------------------------------------------+
```

Other screens: Findings (table, filters, split view as above); File timeline (every event for one file, with undo on applied changes); AI staff (per employee: status, current item, today's counts, approval rate, compute used, link to the Forge run).

In Nextcloud itself: a notification with a deep link for each decision, and in phase 2 a sidebar tab on a file showing its pending changes and findings.

## 9. Fully on-prem models: what in Forge depends on Claude, and how to run without it

### 9.1 What the code shows

Forge routes every model call through one gateway (`gateway.ts`). With `MODEL_PROVIDER=openai` it translates Anthropic Messages to Chat Completions (`openai.ts`). A LAN endpoint needs `FORGE_ALLOW_PRIVATE_PROVIDER=1`, and a non-empty `MODEL_API_KEY` is required or every call returns 401 (`callProvider`). So Forge runs on vLLM today by configuration. What changes in behaviour:

| Area | Where | On an OpenAI-compatible endpoint | Action |
|---|---|---|---|
| Background runs | `agents.ts` `oneQuery`: the Claude Code binary via `@anthropic-ai/claude-agent-sdk`, `preset: "claude_code"` | Works: the binary is pointed at Forge's internal proxy with a run token (`agentEnv`), and `mapModel` maps tier ids to your models. But the harness and its large prompt are tuned for Claude | Keep for exception work; test reliability in the bake-off; see 9.4 for the fallback |
| Context window | `agentEnv` passes Claude tier ids; `KNOWN_WINDOWS` lists them as 1,000,000 tokens | Claude Code will believe it has a far larger window than an open model, compact too late, and die on "context length exceeded" | Set the real window. The pinned binary contains `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, `CLAUDE_CODE_MAX_CONTEXT_TOKENS` and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` (names confirmed present in the binary, semantics to verify). `agentEnv`'s pass-through filter does not match the last one, so it needs a line of code |
| Token counting | `gateway.ts`: `count_tokens` is estimated as characters / 4 | Badly low for Persian and Arabic text | Call vLLM's tokenize endpoint instead |
| Images a bot reads | `openai.ts` `toolResultText` turns an image in a tool result into the text "[image]" | A bot that opens a page image or PDF with its Read tool sees nothing, even on a vision model | Vision goes through the Desk service, which returns text with boxes. Optionally also hoist tool-result images into a user message for vision tiers |
| PDFs | `openai.ts`: document blocks become "this model provider can't read PDFs" | Chat PDF attachments do nothing | Same answer: documents go through the Desk service |
| Tool-call arguments | `openai.ts` `parseArgs` returns `{}` on invalid JSON | A malformed call from a weaker model silently becomes an empty call | Return an explicit error to the model; enable grammar-constrained tool calls on vLLM |
| Thinking | Thinking blocks are dropped; only `delta.content` is read from streams | A reasoning model without a reasoning parser leaks `<think>` text into replies; `jsonOnly` strips it for JSON only | Configure vLLM's reasoning parser so reasoning is separated; strip stray think tags in `fromChatStream` |
| Prompt caching | `cache_control` is ignored in translation | No cost effect on-prem. vLLM's automatic prefix cache still benefits from Forge replaying history byte-for-byte, if requests for one chat or run stick to one replica | Session-affinity routing in LiteLLM |
| Structured output | Coach, reviewer, architect, Loop Master send `output_config.format` JSON schema, translated to `response_format` with `strict` | Works, and vLLM enforces it by guided decoding, which makes it more dependable than free text | Lean on this everywhere |
| Spend control | `meter.ts` prices tokens at Claude prices; Claude Code computes `maxBudgetUsd` from its own table | Dollar caps become a proxy unit, not money | Keep as a unit of compute, set notional prices, and rely on the step cap (`RUN_MAX_TURNS`), which the setup guide already recommends for free models |
| Subagents | Group runs use the Agent tool with teammates as subagents | Weaker models orchestrate subagents poorly | Desk work uses solo runs per employee (`startRun` with `botId`) |
| Connections | `mcphub.ts` `checkUrl`: private addresses are refused; `allowPrivate` is settable only by tests | **An on-prem Desk MCP server cannot be added today** | Add an environment flag, like the provider one |
| Web search | Self-hosted SearXNG and Crawl4AI | Needs the internet | Off for desk bots |
| Nightly practice sessions | `improve.ts`, default mode "practice" | Self-modifying skills on weaker models adds risk | Set to Off or "coach" for desk instances until measured |
| Claude subscription path | `plan.ts` | Not applicable | Leave unset |
| Install and update | `install.sh`, `workspace.Dockerfile`, updater | Pull from apt, NodeSource, npm (including the 400 MB per-platform agent binary), Docker Hub, a git remote | Internal mirrors; pin the SDK version and test before each upgrade |

Not dependent on Claude at all: team machines, approvals and rules, queue, triggers, schedules, goals, memory and skills storage, audit, the web app.

### 9.2 Serving

- **vLLM**, one process per model, on the GPU servers; at least two replicas of the workhorse model on different servers before production.
- **LiteLLM** in front, exposing aliases by function rather than by model name: `forge-fast`, `forge-build`, `forge-deep` for Forge's three tiers, and `desk-extract`, `desk-check`, `desk-vlm`, `desk-embed` for the Desk service. Swapping a model is then a router change.
- Flags that matter: tool-call parser for the model family, reasoning parser, guided decoding, context length set explicitly, and `/models` reporting `max_model_len` so Forge's chat compaction learns the window (`listedWindow` reads that field).

### 9.3 Model tiers per role

Candidates are families I know of; my information may be a year stale. The bake-off decides.

| Alias | Used by | What it must be good at | Candidate families | Rough VRAM (weights + cache) |
|---|---|---|---|---|
| `forge-fast` | Archivist, routing, Claude Code's small-model calls | Quick, reliable tool calls | 20-32B instruct models (gpt-oss-20b, Qwen 14-32B, Mistral Small) | 24-48 GB |
| `forge-build`, `desk-extract` | Clerk, Bookkeeper, most pipeline steps | Tool calling, JSON under schema, Persian and Arabic reading | 100-250B class (gpt-oss-120b, Qwen 235B-class, GLM, MiniMax M2, DeepSeek V3-class) | 80-200 GB |
| `forge-deep`, `desk-check` | Checker, Desk Manager | Reasoning; **a different family from the maker's model**, so errors are less correlated | Another of the above | 80-200 GB |
| `desk-vlm` | Page reading | Document understanding in Arabic script | Qwen-VL class 32-72B, or equivalent | 48-96 GB |
| OCR | Word boxes, second reader | Persian and Arabic print | PaddleOCR Arabic-script, VLM-OCR models; ABBYY FineReader Engine if it wins the test | Small, or CPU |
| `desk-embed` | Search | Multilingual | bge-m3 | Small |

Sizing rule of thumb: VRAM is roughly parameters times bytes per parameter (1 at 8-bit, about 0.55 at 4-bit) plus several to tens of gigabytes for context and concurrency. A workable minimum is two GPU servers: one for the build model, one for the check model plus VLM, OCR and embeddings. Which ProLiant chassis and GPUs are available decides the tier (open question 1). I am not quoting throughput figures; measure them in the pilot.

### 9.4 Guardrails that compensate for weaker models

The principle: **the less a model is asked to decide, and the more of that is machine-checkable, the less its weakness matters.** Three levels of work:

| Level | What | Model freedom | Examples |
|---|---|---|---|
| L0 | Deterministic code | None | Parsing sheets, patching, recalculation, matching, validators, checksums, diff |
| L1 | One-shot model step, no tools, output forced into a JSON schema by guided decoding, temperature 0 | Fills a form | Classify a document (enum), extract fields, map fields to columns, judge a leftover mismatch (enum + reason) |
| L2 | Agentic run with tools (Forge) | Plans and acts, but can only read and propose | Exceptions, investigations, ad-hoc requests, reports, conversation |

- The pipeline that handles the bulk of documents is L0 and L1, run by the Desk service. Forge agents get the exceptions.
- **Confidence is agreement, not self-report.** A value is trusted when independent readers agree and validators pass. A model's own confidence number is ignored.
- **Escalation ladder:** small model, then large model, then a person. Each step up happens on validation failure or disagreement.
- **Maker-checker with model diversity:** the Checker runs on a different model family and re-derives values from the source without seeing the maker's reasoning.
- **Schemas everywhere:** enums instead of free text, citation fields required, identifiers validated by checksum.
- **A golden set as the acceptance gate.** 200-500 of the company's own documents and books with confirmed answers, grown automatically from every human approval and rejection. No model, prompt or OCR change goes live without passing it. This is also what tells you when a new open-weight release is worth adopting.
- **Harness fallback.** Forge has a second agent loop of its own: the chat lane (`runTurn` in `chatlane.ts`, 24 to 60 tool rounds, a short static tool list, a much smaller prompt than Claude Code's). If the bake-off shows open models are unreliable under the Claude Code harness, extend that loop to run background work. Decide from the Phase 0 test; default is to keep Claude Code because it works with configuration only.

## 10. Continuous operation and compute control

**How work starts, without anyone asking:**
- **Events.** Nextcloud posts file events to the Desk service. The service queues items and runs L0/L1 steps itself. When items need an agent, it posts one batched event to a Forge trigger (`deliver` in `triggers.ts`: secret header, delivery id de-duplication, payload saved to `/workspace/.forge/events/`, run at "event" priority). Triggers cap at 256 KB per body and at most 120 events an hour, so the service batches ("12 items need attention"), and the run pulls items with a tool.
- **Schedules.** `routines.ts` for the daily reconciliation run, the morning summary, and month-end close. Forge's cron is Gregorian, so Jalali or Hijri month boundaries are computed by the Desk service, which fires the trigger on the right day.
- **Standing goals.** `goals.ts`, with numbers the Desk service measures itself and reports with evidence through the existing `reportMetric`: "inbox items older than 24 hours" (target 0), "open findings" (target 0), "this month's invoices entered and reconciled" (target 100%). Every run in that team sees the goal and its history.
- **Heartbeat: off by default.** A heartbeat costs a model call per beat even when idle. Events and the queue already wake the team exactly when there is work.

**Control:**
- Per-run step cap (`RUN_MAX_TURNS`, default 300; set lower for desk work) and per-run budget.
- Queue with priorities and a concurrency limit (`queue.ts`, `FORGE_MAX_CONCURRENT_RUNS`), matched to GPU capacity.
- Global hourly and daily caps and the kill switch (`meter.ts`, `/control/stop-all`). Forge has no per-team cap; the spend table is already tagged by chat, so a per-desk daily budget is a small addition.
- In the Desk service: per-desk queue limits, and a cost-per-document figure on the AI staff screen.
- Idempotence: extraction is cached per file hash, so nothing unchanged is read twice.

## 11. Enterprise architecture

**Identity and permissions.** AD is the source of people and groups. Keycloak provides SSO to Nextcloud, the Review app and (phase 2) Forge. Folder permissions are AD groups on team folders. Approver routing reads the same groups. AI employees are accounts in an `ai-staff` group with explicit grants per folder.

**Multi-tenancy.**
- Files: one team folder per department.
- Desk service: one deployment, department as a tenant key with row-level security.
- Forge: **one instance per department** on its own VM. This matches Forge's single-operator design, isolates memory (the `you` store is shared by every team in an instance), budgets and operators, and scales horizontally with no code change. Inside an instance, a connection can be limited to one chat (`inScope` in `mcphub.ts`), so each team uses only its own department's AI accounts.

**Forge's enterprise gaps, and the stance on each:**

| Gap (from the code) | Stance |
|---|---|
| One shared `APP_TOKEN`, no user accounts (`websession.ts`) | Operators only; put it behind SSO in phase 2 |
| SQLite on one node (`db.ts`) | Keep. Forge is not on the staff's critical path: if it is down, people still have their files. VM-level HA plus frequent backup |
| Team machines on the server's own Docker (`DockerRuntime`) | Scale by instance first. The `Runtime` interface in `machine.ts` is the seam for a remote runtime later |
| Internal proxy bound to the local Docker network (`main.ts`) | Fine while machines are local |
| Server runs as root | Dedicated VMs, no other services |
| `egress.ts` describes an allowlist proxy but nothing instantiates it, and the `firewall.ts` it mentions is not in the tree | Close AI worker egress at the network firewall instead: workers reach Forge, the Desk service and nothing else |

**High availability** (phase 1): two Nextcloud app VMs behind HAProxy; PostgreSQL with Patroni on three nodes; Redis Sentinel; ONLYOFFICE Docs in its clustered edition; two Keycloak nodes; Desk API stateless on two VMs with a pool of workers; model replicas on at least two GPU servers; Forge on a VM the hypervisor restarts (runs resume after restart: `requeueInterrupted` in `queue.ts`). The NAS is a single point unless it has its own HA or replication (open question 9).

**Backups.** NAS snapshots hourly and daily, replicated to a second device; PostgreSQL point-in-time recovery; Forge's data directory (`forge.db`, `brain/`, `teams/`) nightly; one immutable or offline copy; a restore test every quarter.

**Scaling path.** More Desk workers on more VMs; more model replicas; more Forge instances. Only if one department outgrows a VM does Forge need a remote runtime.

**Network zones.** Staff zone to the platform; platform to storage and database; AI worker zone with no route to the internet and no direct route to storage.

## 12. Where the Forge-side pieces attach

All paths are under `/Users/kiarashrzg/Documents/claudebot/server/`.

| Need | File and function | Change |
|---|---|---|
| Desk tools for bots | `src/mcphub.ts` (Connections); `canUseTool` in `src/agents.ts` already gates connected tools Allow/Ask/Off and audits each call | Configuration, once private URLs are allowed |
| Allow an on-prem MCP URL | `src/mcphub.ts` `checkUrl` / `allowPrivate` | Add an environment flag |
| Event-driven runs | `src/triggers.ts` `deliver` | None |
| One employee per run | `src/agents.ts` `startRun({ botId })` | None; the trigger and routine already carry a solo bot |
| Schedules and goals | `src/routines.ts`, `src/goals.ts` `reportMetric` | None |
| Desk team template | `src/architect.ts` (`Design`, `TeamLayout`, shapes `pipeline` and `maker_and_checker` exist) | Add a preset that needs no model call |
| Skill with scripts | `src/seed/` and `seedSkills` in `src/improve.ts` | Add a `desk-files` skill: how to use the tools, matching scripts |
| Python libraries on team machines | `deploy/workspace.Dockerfile` | Add pandas and openpyxl. They must be baked in: `pip install` waits for approval and is lost on machine restart |
| Real context window, extra env | `src/agents.ts` `agentEnv`, `oneQuery` `options.env` | Small |
| Steer bots off unreadable files | `src/agents.ts` `canUseTool` | Deny `Read` on images and PDFs when the tier is text-only, with a message naming the Desk tool |
| Translation hardening | `src/openai.ts` `parseArgs`, `fromChatStream`, `toolResultText`; `src/gateway.ts` `count_tokens` | Small, listed in 9.1 |
| Per-desk compute budget | `src/meter.ts` | Small |
| Second chat surface | `src/lanehub.ts` (`Origin.surface`), `src/telegram.ts` as the pattern | Talk bridge, phase 2 |
| Operator SSO | `src/websession.ts` | Phase 2 |

## 13. Phasing

**Phase 0: decisions and bake-offs (2-3 weeks).**
- Hardware inventory: chassis, GPUs, NAS features, hypervisor.
- Editor bake-off: ONLYOFFICE versus Collabora on 30 real workbooks (RTL sheets, Persian and Arabic text, number formats, charts).
- Model bake-off on a first golden set: extraction accuracy in the three languages; tool-calling reliability under the Claude Code harness and under Forge's own loop.
- OCR bake-off on real scans, including the commercial option.

**Pilot, the MVP (one department, about ten people, one desk; 8-12 weeks).**

Includes:
- Nextcloud and ONLYOFFICE on a single VM, Keycloak to AD, storage on the NAS.
- One or two GPU servers with vLLM and LiteLLM.
- Desk service v1: file index, file cards, intake pipeline (classify, file, extract with citations), `set_cell` and `append_rows` through the patcher with post-apply proof, recalculation, protection levels, validators, control totals, changes with undo, one check kind (document to book), findings ledger, decisions, event table.
- Normalisation library for the three languages and calendars.
- Review app v1: decisions, change review with source highlight, findings, file timeline, AI staff.
- One Forge instance: desk template with four employees, Desk connection, one trigger, a daily reconciliation schedule, two standing goals.
- Notifications into Nextcloud.

Excludes: HA; in-editor live updates; row inserts and sheet restructuring; formula authoring in existing books; in-place edits of `.xls` or `.xlsb`; handwriting; mail-in; Talk chat; semantic search; migrating existing shares; iPhone and Telegram surfaces.

Exit criteria: measured extraction accuracy on the golden set, approval rate of proposed changes, zero post-apply proof failures, hours of clerical work displaced, compute per document.

**Phase 1: production for two or three departments (2-3 months).** HA, backups, monitoring, mirrors, one Forge instance per department, more check kinds (book to book, bank statements), earned autonomy per file, per-desk budgets, Forge behind SSO, Talk bridge, full-text search.

**Phase 2: company-wide.** All staff uploading; department-by-department migration from existing shares into team folders (legacy shares mounted read-only as external storage during transition); semantic search; mail-in; Nextcloud sidebar tab; more GPU capacity; row-key provenance so row inserts become safe.

**Phase 3: options.** Database-backed registers for high-contention lists; connectors to accounting or ERP systems; remote runtime for Forge; in-editor live changes.

## 14. Risks, and questions only the owner can answer

**Risks.**
1. **Open-weight model quality**, especially tool calling and Persian. Mitigation: L0/L1 design, golden-set gate, escalation to people. Residual: more decisions reach humans than with a frontier model.
2. **Scan OCR in Persian and Arabic**, and handwriting. Mitigation: double-key reading, arithmetic and checksum checks. Expect a human queue for poor scans.
3. **Claude Code as a harness for non-Claude models.** It is a closed binary tuned for Claude and may drift on upgrade. Mitigation: pin, test, and the fallback loop.
4. **Spreadsheet fidelity in the browser editor**, RTL in particular. Mitigation: the bake-off; desktop Excel remains fully supported.
5. **People and bots editing the same book.** Mitigation: locks, ETags, rebase, waiting changes. Residual: changes queue behind long editing sessions.
6. **Review fatigue.** Too many decisions leads to rubber-stamping. Mitigation: earned autonomy, sampling instead of approving everything, a weekly accuracy figure per employee.
7. **Operational surface.** Nine or more components. Mitigation: phased rollout, Ansible, one owner in IT.
8. **Forge's single-node, single-operator design.** Acceptable while it is off the staff critical path; revisit if operators multiply.

**Open questions, with my default.**

| # | Question | Default if unanswered |
|---|---|---|
| 1 | Which GPUs, how many, in which chassis? | Plan two servers with 4x48 GB or 2x80 GB each; the pilot can start on one |
| 2 | Is SharePoint Server, or another file platform, already in production? | No: Nextcloud |
| 3 | Do staff keep using desktop Excel, or move to the browser? | Both; AI applies changes only when a file is not locked |
| 4 | Which books need a human approval, and who approves per department? | Everything in `Books/` is Ask for four weeks, approver is the department head's group, then relax per file on measured results |
| 5 | May employees ever overwrite formulas, insert rows, or restructure sheets? | Never in the first version |
| 6 | What to do with `.xls`, `.xlsb`, password-protected and macro workbooks? | Convert a copy with consent; patch `.xlsm` without touching macros; protected files become a decision |
| 7 | Calendar, currency and unit conventions per department | Declared per file card; stored representation never converted |
| 8 | Volumes: documents per day, number and size of workbooks | Assume up to 2,000 documents a day, 5,000 workbooks, files under 50 MB; size from the pilot |
| 9 | NAS capabilities: snapshots, replication, HA, NFSv4 | Dedicated NFS export, hourly snapshots, replicate off-box |
| 10 | Hypervisor, and is Kubernetes already run? | VMs with Compose and Ansible |
| 11 | Interface language, and the language employees write in | English interface, content rendered in its own direction, replies in the language the person used |
| 12 | Who supervises the AI employees in each department? | One named AI supervisor per department, plus a platform owner in IT |
| 13 | Version retention | All versions for 13 months, monthly after that |
| 14 | Which accounting or ERP systems hold the other side of reconciliations? | None in the pilot; files only |
| 15 | Budget for commercial components (editor, OCR, Nextcloud subscription) | Editor enterprise edition yes; OCR only if it wins the bake-off |

## 15. Files read for this design

`/Users/kiarashrzg/Documents/claudebot/README.md`, `/Users/kiarashrzg/Documents/claudebot/docs/SETUP.md`, and under `/Users/kiarashrzg/Documents/claudebot/server/`: `src/machine.ts`, `src/team.ts`, `src/agents.ts`, `src/chatlane.ts`, `src/lanehub.ts`, `src/forgetools.ts`, `src/routines.ts`, `src/triggers.ts`, `src/goals.ts`, `src/todos.ts`, `src/approvals.ts`, `src/policy.ts`, `src/rules.ts`, `src/brain.ts`, `src/learning.ts`, `src/improve.ts`, `src/architect.ts`, `src/prompts.ts`, `src/gateway.ts`, `src/openai.ts`, `src/runproxy.ts`, `src/models.ts`, `src/meter.ts`, `src/mcphub.ts`, `src/egress.ts`, `src/websession.ts`, `src/webapp.ts`, `src/db.ts`, `src/env.ts`, `src/audit.ts`, `src/main.ts`, `src/index.ts`, `migrations/`, `deploy/workspace.Dockerfile`, `web/src/App.tsx`, `web/src/queries.ts`, `web/src/screens/More.tsx`, `web/vite.config.ts`, `package.json`. I also searched the locally installed agent binary for environment variable names; I did not run it.
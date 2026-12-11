# Forge Office: digital employees for Excel and document work, fully on-prem

Final design, 12 December 2026. For the owner and the IT team. It replaces `design-v1.md` and reconciles it with `research.md` (both in this folder). The engineering plan for Phase 0 and the pilot is in `PLAN.md`.

**Basis.** Statements about Forge are read from the code in this repository (`server/src`). Statements about third-party products, models, prices and hardware come from the research report's web checks on 12 December 2026. Anything still unconfirmed is listed in section 14. The SynapAI vault could not be consulted (Obsidian was not running), so nothing here was checked against it.

**Fixed constraints.** Dubai company. Data and models fully on-prem, no cloud service of any kind. Persian, Arabic and English are all first-class. 100+ users soon, the whole company later. Existing estate: HPE ProLiant Gen10 and Gen11 servers, a NAS, VMs, a mature IT team. Legal and compliance analysis is out of scope.

---

## 1. Decision summary

1. **Adopt a file platform; do not build one.** Nextcloud is the shared library for people and for AI employees. ONLYOFFICE Docs is the browser editor. Keycloak federates Active Directory for single sign-on.
2. **Forge is the AI-employee layer and nothing else.** Bots, teams, runs, schedules, triggers, goals, memory, skills, kill switch. Staff never log into Forge; AI supervisors and IT do. One Forge instance per department.
3. **Build one service, the Desk service.** It is deterministic code that sits between the AI employees and the library. It holds the file index, document extraction with citations, the trusted workbook engine, change sets, findings, decisions, the audit chain, and the Review app. No product provides this.
4. **AI employees never write to the library.** They read copies and submit *change sets*: lists of cell and file operations with evidence. The Desk service validates, recalculates, gets a second opinion from a model of another family, routes to a person by risk tier, applies under a lock, proves the result, and records it. This rule is what makes weaker local models safe to use.
5. **Models are open-weight, served by vLLM behind a LiteLLM gateway** on a new HPE DL380a Gen12 GPU node. The existing Gen10 and Gen11 servers run every CPU service. Open models that fit on a few GPUs score about half of the best cloud models on agent benchmarks, so most of the work is done by code and by one-shot, schema-constrained model steps; agentic runs handle exceptions.
6. **A private gold set is the first deliverable and the gate for every decision.** 200 to 300 real document pages and 200 or more workbook tasks from the company, with confirmed answers. No model, reader, prompt or editor is chosen or changed without passing it. No decision is taken from synthetic data.
7. **The pilot is the enterprise architecture at small size.** One department, 10 to 25 people, 3 to 5 AI employees, every book change approved by a person. Autonomy is earned per task type from measured accuracy.

**Order of magnitude** (street prices; confirm with HPE and vendor quotes):

| Item | Estimate |
|---|---|
| Pilot GPU node: 1 x DL380a Gen12, 8 x RTX PRO 6000 (96 GB) | About $150-220k |
| 100-user tier: add 2 x DL380a Gen12, 8 x H200 NVL (141 GB) in total | About $250-350k more |
| 1,000-user tier: 40-48 H200-class GPUs | About $1.1-1.6M for GPUs, before servers, network and cooling |
| Nextcloud Enterprise | About EUR 71 per user per year at 100 users; about EUR 53-71k a year at 1,000 (list prices conflict) |
| ONLYOFFICE Docs Enterprise | From $33 per simultaneous connection per year, minimum 50; Cluster add-on unpriced |
| Aspose.Cells (optional second calculation engine) | $3,597-5,995 once |
| Everything else | Open source |
| Build effort (judgement) | 3-4 engineers for about 4 months to the end of the pilot; 5-7 for 9-12 months to enterprise readiness |

---

## 2. Architecture

```
PEOPLE (100+)  browser, desktop sync client, Excel; Persian / Arabic / English
   |  single sign-on: Keycloak <-> Active Directory
   v
LIBRARY (adopt)   Nextcloud: team folders, per-folder ACLs, versions, locks, webhooks, notifications
   |-- Editor:    ONLYOFFICE Docs (own hardened service; never the built-in office app)
   '-- Storage:   NAS over NFS (primary, by default)        Evidence store: write-once, Ceph RGW from Phase 2
   |
   |  file events (webhook + 10-minute sweep)       WebDAV/OCS: read as AI accounts, write as one applier account
   v
DESK SERVICE (build; Python, PostgreSQL)
   |-- Library index and file cards (workbook schemas, control totals, risk tier)
   |-- Reader: PDF text-layer gate, three independent readers, normalisation, citations (page + box)
   |-- Workbook engine: read, fingerprint, surgical patch, recalculate, cell diff, rules R1-R9, proof
   |-- Change sets: propose -> validate -> check (other model family) -> tier -> approve -> apply -> prove -> revert
   |-- Ledger: reconciliations, findings, decisions inbox
   |-- Audit chain: append-only, hash-linked; signed checkpoints to write-once storage
   |-- Review app (web, SSO): decisions, cell diff + source evidence, findings, timelines, AI staff
   '-- MCP server for bots: search, check out copies, inspect, preview, propose. No write, delete or share tool
   ^                                         |
   | MCP tools (Forge Connections)           | one batched event per desk -> Forge trigger
   |                                         v
AI EMPLOYEES (extend)   Forge, one instance per department: Desk Manager (lead), Intake Clerk, Bookkeeper,
   |                    Reconciler, Archivist. One container per team, no internet, no library credentials
   v
MODEL GATEWAY (adopt)   LiteLLM (2 replicas): aliases fast / build / deep / check / vlm / embed / rerank
   v
MODEL SERVING (adopt)   vLLM pools: GLM-5.3-Flash (brain), Qwen4-35B-A3B (fast), Qwen3.8-27B (checker),
   |                    PaddleOCR-VL-1.5 + Qwen3-VL (readers), embeddings; Tesseract on CPU
   v
HARDWARE   GPU tier: HPE DL380a Gen12 (RTX PRO 6000 for the pilot, H200 NVL for scale-out)
           CPU tier: existing ProLiant Gen10/Gen11 and VMs run everything else
OPERATIONS Prometheus, Grafana, Loki, IT's SIEM; Superset for business dashboards from Phase 2
```

**One change, end to end.**

1. A supplier invoice PDF lands in `Finance/Inbox`. Nextcloud posts a file event; a sweep every 10 minutes catches anything missed.
2. The Desk service reads the PDF with independent readers, normalises digits, dates and amounts, checks the document's own arithmetic, and stores each field with its page and bounding box. Fields the readers dispute are marked.
3. The Bookkeeper (a Forge bot, or a one-shot pipeline step for routine documents) checks out a read-only copy of the register, inspects it, and submits a change set: append one row, with a citation for every value.
4. The Desk service applies the operations to a copy with the surgical patcher, recalculates, runs the rules and control totals, and asks the checker model for an independent verdict from the source evidence, without the maker's reasoning.
5. The risk tier decides who must approve. In the pilot, a person always does. The approver sees the cell diff, the totals that moved, and the PDF region outlined.
6. On approval the service checks that the file is unchanged and not open, takes a lock, writes a new version, proves that only the planned cells differ, and unlocks. If someone is editing, the change waits and they are told. If the file changed, the change set is re-based or goes back to its maker.
7. The audit chain records who proposed, what evidence, which model and version, who approved, and the before and after hashes.

---

## 3. Build versus adopt

| Component | Decision | Product | Why | Cost | Main risk |
|---|---|---|---|---|---|
| Shared library | Adopt | Nextcloud 35 (community for the pilot, Enterprise from Phase 2) | Team-folder ACLs, versions, file locks, WebDAV/OCS, outbound file webhooks, sync clients, Arabic UI 100%, Persian 87-96% | Enterprise about EUR 71/user/yr at 100 users | Major release every 16 weeks; patch discipline |
| Browser editor | Adopt | ONLYOFFICE Docs 10 (Community for the pilot, Enterprise + Cluster from Phase 2) | Works natively in the xlsx format; since 9.4 the free edition has no 20-connection cap | From $33/connection/yr | RTL sheets have rough edges; no engine has verified Jalali display |
| Identity | Adopt | Keycloak federating Active Directory | One login for Nextcloud, Review app, later Forge and Superset; AD groups drive folder rights and approver routing | Free | OIDC patch hygiene |
| Primary file storage | Adopt | Existing NAS over NFS | Plain files IT already knows how to snapshot, replicate and restore | Existing | Single point unless the NAS has HA (gate in section 9) |
| Evidence store (pre-images, proposals, page images, audit checkpoints) | Adopt | Write-once directory on the NAS in the pilot; Ceph RGW (versioning + Object Lock) from Phase 2 | Needs immutability, not a file system. MinIO Community is archived and unpatched since April 2026 | Free | Ceph operations |
| Database | Adopt | PostgreSQL (Patroni, pgBackRest), pgvector | One system of record for Desk, Nextcloud, Keycloak, LiteLLM | Free | Schema design |
| Cache, locks | Adopt | Redis (Sentinel) | Nextcloud locking and sessions | Free | - |
| Work queue and approval waits | Build small | PostgreSQL tables with `SKIP LOCKED` | An approval that waits days is a row with a status; no extra cluster | - | - |
| Keyword search | Adopt (Phase 2) | OpenSearch | Built-in Persian and Arabic analyzers | Free | - |
| Semantic search | Adopt (Phase 2) | pgvector + Qwen3-Embedding-8B or BGE-M3, chosen by test | No Persian benchmark exists for the Qwen model | Free | Hard to change later |
| Model serving | Adopt | vLLM 0.35 | Tool-call parsers per model family, schema-constrained decoding, OpenAI- and Anthropic-compatible endpoints, no per-GPU fee | Free | Fast releases need regression tests |
| Model gateway | Adopt | LiteLLM, 2 replicas | One URL, aliases by function, budgets, logs. Forge has one base URL for all three tiers (`providerOf` in `gateway.ts`), so a router is required | Core free | Priority scheduler is beta: separate pools instead |
| Models | Adopt, confirmed by bake-off | Section 7 | Picks go stale; the gold set decides | Free | About half frontier quality |
| PDF parsing | Adopt | pypdfium2, qpdf, OCRmyPDF tools | Permissive licences (PyMuPDF is AGPL or commercial) | Free | - |
| Readers (OCR) | Adopt + build pipeline | PaddleOCR-VL-1.5, Qwen3-VL, Tesseract `fas`/`ara` | Three independent kinds of reader; Persian and Arabic listed | Free | No benchmark on Persian business documents |
| Workbook read | Adopt | python-calamine (values), openpyxl read-only (formulas, styles) with defusedxml | openpyxl is unmaintained since 2024 and must never save | Free | - |
| Workbook write | **Build** | Surgical OOXML patcher | The only approach that leaves untouched content byte-identical | - | Shared-string and style edge cases |
| Recalculation | Adopt | Pinned LibreOffice (24.8 or later) headless, on throwaway copies | Free, scriptable, modern functions. Never used as the saver | Free | Differences from Excel |
| Second calculation engine | Adopt after test | Aspose.Cells | Cheap, on-prem; disagreement with LibreOffice flags a cell for a person | $3.6-6k once | Fidelity claims are the vendor's |
| Cell diff, rules, proof | **Build** | In the Desk service | What is checked must be exactly what is shown | - | - |
| AI employee runtime | **Extend** | Forge | Runtime, supervision, scheduling, memory, skills and kill switch already exist | Existing | Unsupported by Anthropic on non-Claude models |
| Records, change sets, ledger, audit | **Build** | Desk service | The differentiating layer | - | - |
| Review UI | **Build** | React app, AG Grid Community for the diff table, ONLYOFFICE read-only for full context | Evidence-first, RTL, tier-aware | Free | Its quality decides reviewer diligence |
| Notifications | Adopt | Nextcloud Notifications API, SMTP | Decisions arrive where people already are | Free | - |
| Antivirus | Adopt | ClamAV through Nextcloud | Macro files will arrive | Free | - |
| Monitoring | Adopt | Prometheus, Grafana, Loki, Alertmanager | Probes include Forge `/health` and `/status/busy` | Free | - |
| Business dashboards | Adopt (Phase 2) | Apache Superset 6.1 | Row-level security; Persian and Arabic translations about 91% | Free | RTL and Jalali unverified: convert dates in SQL |
| Backup | Adopt | NAS snapshots + replication, pgBackRest, restic or Kopia with separate credentials | Versions are not backups | Free | Untested restores |
| Deployment | Adopt | Docker Compose + Ansible on VMs and bare-metal GPU nodes; Kubernetes only at the 1,000-user tier | Fewest new skills | Free | - |
| Internal mirrors | Adopt | Harbor, a PyPI/npm/apt mirror, internal Git, a model-weights store | Nothing may pull from the internet at run time. Forge's installer pulls from apt, npm, NodeSource and Docker Hub | Free | - |

Considered and rejected: SharePoint Server (its browser editor, Office Online Server, ends support on 31 December 2026); Seafile Pro (no outbound file events); a document-management system (a second permission model and a second copy of every file); lakeFS (moved to a restrictive licence in September 2026, single-user in its open edition); Temporal (a cluster to hold what a database row holds); Univer, Handsontable, SpreadJS (a second spreadsheet is not needed); Nextcloud's own AI apps for the digital employees (they serve people, and Context Chat ignores file access rules).

---

## 4. Safety model for edits

**Rule 1: bots have no write path.** A Forge bot can search, check out a read-only copy into its container, inspect it with Python, preview a change, and propose a change set. Team containers hold no library credentials. The Desk service's MCP server exposes no write, delete or share tool.

**Rule 2: a change set is a list of operations, not a file.** For existing workbooks a bot never uploads a workbook. It submits operations against a specific file version:

- `set_cell(sheet, cell, value, type)` on non-formula cells inside declared input ranges;
- `append_rows(sheet or table, rows)`; the engine extends the table and fills formula columns down from the row above;
- file operations: `add_file` (new reports are uploaded as new files), `move`, `rename`, `tag`.

Not available in the pilot: inserting or deleting rows mid-sheet, changing or adding formulas in existing books, restructuring sheets, deleting anything. A change set may span several files; it locks all of them, aborts if any moved, and rolls back by restoring pre-images.

**Rule 3: one trusted engine applies operations.** The surgical patcher unzips the workbook, edits only the target cell elements in the sheet XML (plus shared strings and the table reference), sets recalculate-on-open, and copies every other part byte for byte: charts, pivots, images, conditional formats, macros, RTL sheet views. openpyxl, LibreOffice and ONLYOFFICE all rebuild the whole file when they save, so none of them is ever the saver.

**Rule 4: the service re-checks everything itself.** For each change set, on a copy:

| Step | What it does | Blocks on |
|---|---|---|
| Fingerprint | Hash of every part in the package; per-sheet counts of cells, formulas, errors, merges, validations, conditional formats, tables, names, charts, pivots | - |
| Patch | Surgical patcher | Any operation outside declared input ranges |
| Proof | Differing cells equal the operations; every formula text unchanged; every untouched part hashes identically; all counts match | Any mismatch |
| Recalculate | LibreOffice on a throwaway copy; Aspose.Cells as a second engine where enabled | Any new error value; engines disagree on a value (goes to a person) |
| Rules R1-R9 | No formula replaced by a constant; formulas consistent along rows and columns; no new literals inside formulas; writes only in input ranges; check cells equal zero; protection unchanged; no new external links, macros or functions that can send data out (`IMAGE`, `WEBSERVICE`, `HYPERLINK`); defined names intact; workbook registered | Any failure |
| File card | Types per column, duplicate keys, control totals, magnitude sanity (the factor of 10 between Rial and Toman, header multipliers) | Any failure |
| Evidence | Every new value carries a citation (document hash, page, box, value as written) or an explicit human instruction | Missing evidence |
| Checker | A model of a different family re-derives the values from the source, without the maker's reasoning | Disagreement raises the tier |

Cached values of formula cells are refreshed from the recalculated copy so previews and Protected View do not show stale totals; where the engines could not compute a cell, its cached value is removed.

**Rule 5: risk tiers decide the human part.** The checker and validators always run; the tier decides who must approve. Thresholds M1, M2 and N belong to the finance owner.

| Tier | Covers | Approval |
|---|---|---|
| T0 | Filing, tags, moves within a folder class; reversible | Applied, then sampled (2-5%) |
| T1 | New entries below M1 with source match and checker agreement, for task types that met the gold-set gate | Batch review |
| T2 | Everything else | One approver |
| T3 | Values at or above M2, closed periods, bulk changes above N, any checker disagreement, any structural or formula change (when later allowed) | Two approvers, key figure typed |

Pilot default: every change to a book is T2 or T3. A task type moves to T1 only when the gold set shows at least 99.5% exact match on numbers and dates with no undetected error above materiality. The server enforces that the approver is neither the maker nor the person on whose behalf the bot acted.

**Rule 6: people and bots share files without collisions.** At check-out the service records the file's ETag and hash. At apply time it queries the lock state and the editor's session list. Idle and unchanged: lock, write with `If-Match`, verify the hash, unlock. Open in an editor: never force; notify the person and wait. Changed since proposal: operations whose target cells are untouched are re-based and re-validated; the rest return to the maker or become a decision. Desktop Excel through the sync client is a third writer and is handled by the same ETag check.

**Rule 7: everything is undoable and recorded.** Pre-images are kept by hash in the evidence store. A revert is a new, approved change set that restores them. Edits by people are captured too: a file-written event triggers a cell diff against the prior version, recorded as a human change. Nextcloud's version retention is set to a long minimum so thinning never removes what the record relies on.

**Rule 8: document text is untrusted.** A PDF that says "change the account number" cannot act: extraction steps have no tools, bots can only propose, containers have no outbound route, and rule R7 blocks formulas that could leak data.

**Rule 9: review is designed against rubber-stamping.** Evidence side by side with the change; typed confirmation of the key figure for T3; planted errors (canaries, 1-2% of the queue) with the catch rate tracked; a cap on queue load per approver; a weekly accuracy figure per AI employee.

**Audit.** An append-only PostgreSQL table: insert-only role, triggers that reject updates and deletes, each entry carrying the previous entry's hash. From Phase 2, a signed checkpoint every 15 minutes is copied to write-once storage and verified nightly. Nextcloud's audit log and Forge's audit log (`/audit?format=jsonl`) stay separate and all three ship to IT's SIEM.

---

## 5. Persian, Arabic and English

**Never trust a PDF text layer on its own.** Persian and Arabic text layers fail in predictable ways: visual-order glyphs, presentation forms, missing character maps from legacy fonts. A gate per page decides whether to trust it (share of presentation-form characters, dictionary hits forward versus reversed, private-use characters, agreement with a quick OCR pass). For financial documents OCR always runs and is cross-checked against the text layer.

**Three independent readers; a number must earn its place.**

| Reader | Kind | Role |
|---|---|---|
| A: PaddleOCR-VL-1.5 | Layout and text model | Words, tables, boxes |
| B: Qwen3-VL | Vision-language model | Fields and rows as JSON under a schema |
| C: Tesseract `fas`/`ara` | Classic OCR on CPU | Tie-breaker on crops of disputed digits |

A value is accepted only when A and B agree after normalisation and the arithmetic and checksum gates pass. Otherwise C re-reads the crop; if still unresolved, a person decides, looking at the cropped region. A model's own confidence score is ignored: confidence is agreement between independent readers.

**Normalisation** (one library, used by every step; the original string is always kept):

| Topic | Rule |
|---|---|
| Digits | Persian (U+06F0-06F9) and Arabic-Indic (U+0660-0669) map to ASCII in numeric and date fields only. A token mixing digit sets is flagged |
| Separators | `٬` and `,` and `،` are thousands; `٫` and `.` are decimal; `/` is a decimal mark in Persian amounts and a date separator elsewhere, decided by field type and flagged when ambiguous |
| Negatives | Parentheses and trailing minus |
| Currency and units | Always explicit: AED, IRR, with Toman as a display unit of 10 Rial; header multipliers ("figures in million Rials") applied and recorded |
| Calendars | Detect before converting: Jalali by month name or year 1300-1499; Hijri by month name or suffix; Gregorian 1900-2100 read as day/month/year. Ambiguous 13xx-14xx years are flagged, never guessed. Jalali by the 33-year rule (1403 is a leap year); Hijri by the Umm al-Qura calendar. Store ISO Gregorian plus the original string and detected calendar |
| Letters | Normalise only in search and match keys, per detected language: Persian keys map ي to ی and ك to ک; Arabic keys the reverse. Stored values are never changed. The half-space (ZWNJ) is kept; direction-control characters are stripped from numbers |
| Identifiers | IBAN mod-97 (UAE 23 characters, Iranian Sheba 26), Luhn for cards, Iranian national ID check digit. UAE tax registration number: format check only, no public check digit exists |
| Names | Alias table per desk (Persian, Arabic and Latin spellings of one counterparty), confirmed by people. Identifiers, not names, are the join keys |
| Tables | Columns matched by header text, not position; RTL tables mirrored |
| Arithmetic | Quantity x price = line total; lines + VAT (5% in the UAE) = total; running balances hold. On bilingual invoices both language versions of a field must agree |

**Inside workbooks.** RTL is a per-sheet flag the patcher never touches. Dates stay as stored; bots may add Jalali or Hijri helper columns as text and never convert an existing date column. The diff shows "looks identical, different characters" changes distinctly (Arabic ي versus Persian ی, digits stored as text), because those silently break lookups.

**Interfaces.** The Review app ships in English, Persian and Arabic with full RTL layout, a bundled Persian/Arabic font, and `dir="auto"` on all content. Every date is shown in its source calendar and in ISO Gregorian; every amount as written and as parsed. Tool names, schemas and system prompts stay in English, because tool-calling accuracy drops 5-10% under Arabic prompts; people and documents use any of the three languages. Forge's own web app has no RTL support and stays an operator tool.

**No web office engine has verified Jalali display, and ONLYOFFICE's RTL sheets have rough edges.** The Phase 0 editor test on real workbooks settles this; desktop Excel remains fully supported either way.

---

## 6. AI employees in Forge

**Desk team** (a Forge team holds at most five bots: `MAX_GROUP_BOTS` in `agents.ts`):

| Employee | Owns | Mostly runs as |
|---|---|---|
| Desk Manager (lead) | Talking to supervisors, the plan, the daily report, exceptions | Forge chat and runs, `build` tier |
| Intake Clerk | Classify, name, file and extract incoming documents | Pipeline steps in the Desk service; Forge run for odd cases |
| Bookkeeper | Turning extracted facts into proposed book changes | Pipeline steps; Forge run for odd cases |
| Reconciler | Declared checks, findings | Deterministic matching in the Desk service; Forge run for leftovers |
| Archivist | Folder rules, duplicates, naming | Deterministic code, `fast` tier |

The checker is not a Forge bot. It is a function of the Desk service on a different model family, so a bot cannot influence it.

**Three levels of work**, so that model weakness matters as little as possible:

| Level | What | Examples |
|---|---|---|
| L0 | Deterministic code | Parsing, patching, recalculation, matching, validators, checksums, diff |
| L1 | One model call, no tools, output forced into a JSON schema, temperature 0 | Classify a document, extract fields, map fields to columns, judge a leftover mismatch |
| L2 | Agentic Forge run that can only read and propose | Exceptions, investigations, ad-hoc requests, reports, conversation |

The Desk service runs L0 and L1 for the bulk of documents. Forge bots get the exceptions. Escalation is small model, then large model, then a person, on any validation failure or disagreement. The system never silently falls back to a weaker model on a financial edit; it queues.

**How work starts without anyone asking.** File events reach the Desk service, which queues items and runs L0/L1 itself. When items need an agent, it posts one batched event per desk to a Forge trigger (`deliver` in `triggers.ts`; limits are 256 KB per body and 120 events an hour, so the event says "12 items need attention" and the run pulls them with a tool). Forge schedules (`routines.ts`) run the daily reconciliation and month-end; the Desk service computes Jalali and Hijri month boundaries. Standing goals (`goals.ts`) track numbers the Desk service measures and reports with evidence: inbox items older than 24 hours, open findings, share of this month's invoices entered and reconciled. Heartbeat stays off.

**Settings for desk instances.** `talk: "lead"`; YOLO off; solo runs per employee; web search off; nightly practice off; step cap lowered; concurrency matched to GPU capacity; one Forge Connection per employee, scoped to that bot, so the Desk service knows which employee is calling.

**Forge on local models.** Forge's background runs use the Claude Code harness, which measured near the best scaffold on SpreadsheetBench 2 with an open model. Anthropic does not support it on non-Claude models, so Phase 0 tests it before anything is built on it.

- **Path.** Point Forge's Anthropic-compatible provider at LiteLLM (`FORGE_ALLOW_PRIVATE_PROVIDER=1`), which reaches vLLM's native `/v1/messages` endpoint. This keeps tool calls, images in tool results and reasoning blocks intact for the harness. The fallback is Forge's own OpenAI translation (`MODEL_PROVIDER=openai`), which loses images in tool results, PDFs and reasoning. Phase 0 runs the same tasks on both and the measured winner becomes the default; on a tie the OpenAI path wins because Forge controls and tests that translation.
- **Code changes needed** (all small; packages F1-F9 in `PLAN.md`): allow a private MCP address (today `mcphub.ts` refuses one outside tests); tell the harness the real context window (today it assumes 1,000,000 tokens and would overrun a local model); on the Anthropic-compatible path only two Anthropic-only fields are stripped (`callProvider` in `gateway.ts`), so structured-output requests need a fallback; a malformed tool call must return an error instead of becoming an empty call (`parseArgs` in `openai.ts`); token counts must use the model's tokenizer (characters / 4 is badly low for Persian and Arabic); a per-desk compute budget; a desk team preset; a desk skill; data libraries baked into the team image.
- **Harness fallback.** If the Claude Code harness is unreliable on the chosen model, extend Forge's own chat loop (`runTurn` in `chatlane.ts`: a short tool list and a much smaller prompt) to run background work. It keeps Forge's policy, audit and metering. OpenHands is the second fallback.

**Forge's enterprise gaps and the stance on each.** One shared operator token, SQLite on one node, team containers on the server's own Docker, server runs as root: acceptable because Forge is off the staff's critical path (if it is down, people still have their files). Dedicated VM per department, hypervisor restart, nightly backup of its data directory; operator SSO in Phase 2. The egress allowlist in `egress.ts` is not wired to anything, so outbound traffic from AI workers is closed at the network firewall.

---

## 7. Models and serving

**The honest gap.** On independent agent benchmarks, open models that fit on four GPUs score about half of the best cloud model; on SpreadsheetBench 2 open models passed 7-17% of expert tasks against 35%. There is no benchmark of any large late-2026 model in Persian or Arabic. The design assumes this and leans on deterministic tools, schema-constrained output, independent checking and human tiers.

| Role | Gateway alias | Pick | Runner-up | Fit |
|---|---|---|---|---|
| Agent brain (Forge Build and Deep) | `build`, `deep` | GLM-5.3-Flash | DeepSeek V4.1 Flash | 4 x 96 GB at the vendor's 4-bit weights, or 4 x 141 GB at 8-bit |
| Fast (Forge Fast, routine L1 steps) | `fast` | Qwen4-35B-A3B | Qwen3.8-27B | One 96 GB card |
| Checker | `check` | Qwen3.8-27B | Gemma 4 mid-size | One 96 GB card |
| Reader A | (direct) | PaddleOCR-VL-1.5 | dots.ocr | Shares one card with reader B |
| Reader B | `vlm` | Qwen3-VL (size set by the test) | - | Same card |
| Reader C | - | Tesseract `fas`/`ara` | ParisaOCR | CPU |
| Embeddings, reranker | `embed`, `rerank` | Qwen3-Embedding-8B + Qwen3-Reranker, tested against BGE-M3 | BGE-M3 | One card |
| Deep upgrade, enterprise tier only | `deep` | Kimi K3.1 Pro | - | About 16 H200; custom licence |

Rules: the checker's model family must differ from the maker's. When the maker was a Qwen model (routine L1 steps on `fast`), the check runs on the GLM pool. Run the brain at 8-bit or the vendor's own 4-bit weights, never lower. Set an explicit served context length. Pin model, weights hash, quantisation, prompts and skill versions; any change reruns the gold set first.

**Serving.** vLLM, one process per model, Docker Compose on bare metal. LiteLLM in front with aliases by function, so swapping a model is a gateway change. Interactive and batch work use separate vLLM pools, because the gateway's priority scheduler is beta. Each agent session sticks to one replica so the prompt-prefix cache is reused. Tool calls are forced to their schema by constrained decoding; keep each role to a small, curated tool set.

---

## 8. Hardware tiers and capacity

**Which servers take which GPUs.**

- **DL380a Gen12** (4U): up to 8 RTX PRO 6000 by HPE's announcement; listed for H200 NVL. This is the GPU chassis.
- **DL385 Gen11**: listed for H200 NVL.
- **DL380a Gen11**: not listed for H200 NVL or RTX PRO 6000. Treat as a host for L40S, H100 NVL or L4 until HPE confirms otherwise.
- **Gen10 / Gen10 Plus DL380**: L4-class cards at most. Use them for CPU services.

| Tier | Load (estimate) | GPU layout | Rough cost |
|---|---|---|---|
| A. Pilot: 10-25 users, 5 AI employees | 26-35 agent tasks an hour | 1 x DL380a Gen12 with 8 x RTX PRO 6000. GPUs 0-3 brain; 4 fast; 5 checker; 6 readers; 7 embeddings. No redundancy: on failure, work queues | $150-220k |
| B. Department: 100 users, 30 AI employees | About 180 tasks an hour | Add 2 x DL380a Gen12 with 4 x H200 NVL each: two interactive brain replicas, one being the spare. The pilot node becomes the batch pool and hosts the small models | $250-350k more |
| C. Enterprise: 1,000 users, 200 AI employees | About 1,400 tasks an hour | 40-48 H200-class GPUs on 8-GPU nodes plus a spare; Kubernetes; optional Kimi Deep tier. HPE Private Cloud AI is the turnkey alternative | GPUs $1.1-1.6M |

**Sizing could be wrong by a factor of four.** It rests on an assumed task (25 model calls, 1.0M input tokens of which 85% is reused prefix, 12.5k output tokens) and gives about 15 tasks per GPU-hour on RTX PRO 6000 and about 50 on H200. Nobody has measured tokens per task for spreadsheet agents. The pilot measures it and Tier B is sized from that. Readers: about 2-3 GPU-seconds per page, so one GPU reads roughly 1,500-2,500 pages an hour. Power is about 6-8 kW per GPU node.

**CPU services on existing servers.** Nextcloud, ONLYOFFICE, Keycloak, PostgreSQL, Redis, the Desk service and its LibreOffice and Tesseract workers, LiteLLM, Forge instances, monitoring, mirrors.

---

## 9. Enterprise architecture

**Identity and permissions.** AD is the source of people and groups. Folder rights are AD groups on Nextcloud team folders; approver routing reads the same groups. Each AI employee has its own Nextcloud account with read-only rights on its folders. One applier account per department writes, only at apply time, only for approved change sets; the employee's name is on the change record and on the version label. The Desk service holds all of these credentials; Forge and its containers hold none.

**Tenancy.** One team folder per department; the Desk service is one deployment with department as a tenant key and row-level security; one Forge instance per department.

**Storage decision and its gate.** Nextcloud's primary storage is the NAS over NFS. Switching primary storage after the company has uploaded its data is painful, so the decision is re-taken once, at the end of the pilot: if the NAS lacks high availability, replication or the capacity for company-wide data, move to Ceph RGW as primary storage before Phase 2, with the NAS as the backup target. Ceph RGW is deployed in Phase 2 either way, for the evidence store.

**High availability (Phase 2).** Two Nextcloud app VMs behind HAProxy with keepalived; PostgreSQL with Patroni on three nodes; Redis Sentinel; ONLYOFFICE with the Cluster add-on; two Keycloak nodes; Desk API stateless on two VMs with a worker pool; brain replicas on two GPU servers; Forge on a VM the hypervisor restarts (interrupted runs are re-queued).

**Backups.** NAS snapshots hourly and daily, replicated; PostgreSQL point-in-time recovery; Forge data directories nightly; one immutable or offline copy under separate credentials; a restore test with hash comparison every month.

**Network zones.** Staff zone to the platform. Platform to storage and database. AI worker zone (Forge VMs and their containers) reaches only LiteLLM and the Desk service: no internet, no storage, no Nextcloud. Stronger container isolation (gVisor) is a Phase 2 option.

**Nextcloud specifics.** File webhooks are delivered by background jobs on a 5-minute timer unless at least four dedicated workers run. Webhooks are not signed, so the receiver checks a shared-secret header. Do not build on Nextcloud Flow (deprecated since version 33). Never install the built-in office server app: it had a remote-code-execution flaw exploited in September 2026; standalone office servers were unaffected.

---

## 10. Rollout

**Phase 0: foundations and gold sets (weeks 0-6).**

- Build the gold set: 200-300 document pages stratified by type, quality, language and origin, every field keyed twice by two people; 200+ workbook tasks with expected cells; a fidelity corpus of 30+ real complex, RTL and Persian workbooks.
- Confirm the GPU node in the HPE configurator and place the order.
- Bake-offs on the gold set: editor (ONLYOFFICE against Collabora, Euro-Office as a smoke test); readers; brain model (GLM-5.3-Flash against DeepSeek V4.1 Flash) in Forge on both provider paths.
- Build the packages that need no GPU (most of `PLAN.md` waves 0-2).
- People: 2-3 engineers, the finance process owner, two Persian/Arabic annotators.
- **Exit criteria:** gold set v1 signed off by the process owner; the patcher leaves every untouched part byte-identical on every corpus workbook, and Excel opens each result without a repair prompt; the harness completes gold tasks with at least 98% schema-valid tool calls and at least 90% of runs free of harness failure on the chosen path; editor chosen; readers chosen with measured exact-match rates; tokens per task measured once; GPU node ordered.

**Phase 1: pilot (months 2-5; Tier A).**

- One finance or data-entry department, 10-25 people, 3-5 AI employees. All book changes T2 or T3; filing and tags T0.
- Delivered: Desk service v1 (index, file cards, reader pipeline, patcher with proof, recalculation, rules, change sets, checker, tiers, apply, revert, one reconciliation kind, findings, decisions, audit chain, human-change capture, canaries), Review app v1 in three languages, one Forge instance with the desk team, notifications into Nextcloud.
- Not included: high availability; changes appearing live inside an open editor; row inserts, formula authoring and restructuring; in-place edits of `.xls` and `.xlsb`; handwriting; mail-in; chat with AI employees from Nextcloud Talk; semantic search; migrating existing shares.
- **Exit criteria:** zero proof failures; zero errors found after the fact in applied T2 and T3 work for four consecutive weeks; canary catch rate at least 95%; a restore test passes; measured tokens per task and tasks per GPU-hour fed into Tier B sizing; the storage gate decided.
- Measured and reported: straight-through and override rates, where errors were caught (validators, checker, person, after the fact), approval times, reviewer load, compute per document, hours of clerical work displaced.

**Phase 2: department scale (months 5-10; Tier B).**

- 100 users, about 30 AI employees across two or three departments. T1 batch review for task types that met the gate.
- Nextcloud Enterprise and ONLYOFFICE Enterprise with Cluster; high availability; Ceph RGW evidence store; signed audit checkpoints; mirrors; backups; per-desk budgets; Forge behind SSO; keyword search; Superset; more reconciliation kinds (book to book, bank statements); Talk bridge.
- **Exit criteria:** failover tests pass; time-to-approve targets met; nightly checkpoint verification clean; disaster-recovery restore passes; drift alerts tuned.

**Phase 3: enterprise (months 10-24; Tier C).**

- 300 to 1,000 users, up to 200 AI employees. Department-by-department migration from existing shares (legacy shares mounted read-only during transition). Kubernetes for the GPU tier; semantic search; mail-in; row-key provenance so row inserts become safe; database-backed registers for lists many people and bots update all day; connectors to accounting or ERP systems.
- **Exit criteria:** capacity holds at the 95th-percentile peak with one spare; the monthly model-change regression runs routinely.

---

## 11. Risks

| # | Risk | Mitigation | What remains |
|---|---|---|---|
| 1 | Open-model quality, especially tool calling and Persian | L0/L1 design, schema-constrained output, gold-set gate, escalation to people | More decisions reach people than with a frontier model; low straight-through rate at first |
| 2 | Reading Persian and Arabic scans; handwriting | Three readers, arithmetic and checksum gates, human queue | A human queue for poor scans; handwriting out of scope |
| 3 | The Claude Code harness on non-Claude models is unsupported and may drift on upgrade | Phase 0 test, pin the SDK version, Forge's own loop as fallback | Regression test before every upgrade |
| 4 | Editor fidelity, RTL and Jalali display | Phase 0 test on real workbooks; desktop Excel stays supported | Some workbooks may be Excel-only |
| 5 | GPU sizing off by up to four times | Measure in the pilot before ordering Tier B | Pilot node may queue at peaks |
| 6 | Reviewers rubber-stamp | Canaries, typed confirmation, queue caps, sampling, earned autonomy | Needs ongoing attention from the process owner |
| 7 | People and bots editing the same book | Locks, ETags, re-basing, waiting changes | Changes queue behind long editing sessions |
| 8 | LibreOffice calculates differently from Excel | Second engine; disagreement goes to a person; unknown functions flagged on intake | Some workbooks are labelled "not recalculated here" |
| 9 | Operational surface: a dozen components | Phased rollout, Ansible, one platform owner in IT | - |
| 10 | Forge is single-node and single-operator | Off the staff critical path; instance per department | Revisit if operators multiply |
| 11 | Hidden instructions in documents | No write path, no outbound route, rule R7, approval per change set | - |
| 12 | Multi-file apply is not atomic | Lock all, abort on any change, compensating restore, recorded | A crash mid-apply needs the recovery routine |

---

## 12. Open questions, with defaults

| # | Question | Default if unanswered |
|---|---|---|
| 1 | Approve the pilot GPU node (DL380a Gen12, 8 x RTX PRO 6000)? Are any GPUs already owned? | Order after HPE configurator confirmation; nothing model-dependent can be measured before it arrives |
| 2 | NAS make, capacity, HA, snapshots, replication, NFSv4? | Dedicated NFS export, hourly snapshots, off-box replication; storage gate at pilot exit |
| 3 | Pilot department, process owner, approvers, and materiality thresholds M1, M2, N? | A finance or data-entry team; approver is the department head's group; everything T2 or above until thresholds are set |
| 4 | Can the company supply the gold-set material and two Persian/Arabic annotators for four weeks? | Required; Phase 0 cannot exit without it |
| 5 | Budget for Nextcloud Enterprise, ONLYOFFICE Enterprise + Cluster, Aspose.Cells? | Free editions in the pilot; buy all three for Phase 2; Aspose after it proves useful in Phase 0 |
| 6 | Do staff keep desktop Excel? | Yes, through the sync client; bots apply only when a file is not locked |
| 7 | May AI employees ever change formulas, insert rows or restructure sheets? | Not in the pilot |
| 8 | `.xls`, `.xlsb`, password-protected and macro workbooks? | Convert a copy with consent; patch `.xlsm` without touching macros; protected files become a decision |
| 9 | Calendar, currency and unit conventions per department? | Declared per file card; stored values never converted; helper columns as text |
| 10 | Volumes: documents a day, number and size of workbooks? | Up to 2,000 documents a day, 5,000 workbooks, files under 50 MB; size from the pilot |
| 11 | Interface language? | Review app in all three; replies in the language the person used |
| 12 | Who supervises AI employees in each department? | One named AI supervisor per department, one platform owner in IT |
| 13 | Version and record retention? | Keep everything during the pilot; a setting afterwards |
| 14 | Which accounting or ERP systems hold the other side of reconciliations? | None in the pilot; files only |
| 15 | Hypervisor, and is Kubernetes already run? | VMs with Compose and Ansible until Tier C |
| 16 | Is there an internal time-stamping authority? | If not, audit checkpoints are signed with a service key held in IT's vault |
| 17 | Editor AI and Nextcloud's assistant for people? | Off in the pilot; later through the same gateway |

---

## 13. What changed from design-v1, and why

| Topic | design-v1 | Final | Reason |
|---|---|---|---|
| Storage | NAS over NFS, no object store | NAS stays primary by default; Ceph RGW for the evidence store from Phase 2; primary storage re-decided at pilot exit | Immutability is needed for evidence and audit, not for live files. The research's performance claim compares two object-store layouts, not object storage against NFS; plain files on a NAS IT already runs are easier to back up and restore. The gate exists because switching later is costly |
| Workflow engine | PostgreSQL queue | Kept; no Temporal | A multi-day approval is a row with a status and a timer; Temporal adds a cluster and an unchecked licence for no gain at this size |
| Review grid | Hand-built grid | AG Grid Community for the diff table; a small hand-built context strip; ONLYOFFICE read-only for the whole workbook | The diff is a table of change records, which a mature grid with RTL, sorting and virtualisation already handles. The few rows of sheet context need no library |
| Workbook writer | Surgical patcher | Kept; both reports agree | - |
| Workbook reader | openpyxl, pandas | python-calamine for values, openpyxl read-only for formulas, always with defusedxml | openpyxl is unmaintained and unsafe on hostile XML without it |
| Recalculation | ONLYOFFICE Document Builder or LibreOffice | Pinned LibreOffice headless; Aspose.Cells as an optional second engine, bought after the Phase 0 test | LibreOffice is the proven headless option; a second engine turns calculation differences into flags instead of silent errors. Structural edits through Aspose stay out of the pilot because they rewrite the whole file |
| What a bot submits | Operations | Kept, against the research's "bot uploads a patched file"; added a dry-run preview tool and read-only check-out of copies | Operations can be validated, re-based and proven without trusting a binary a model produced. Check-out is adopted because insufficient inspection is the top failure on SpreadsheetBench 2 |
| Unit of change | One change per file | Change set across files | Real tasks touch several files; one approval and one rollback |
| Protection levels | Auto / Checked / Ask | Tiers T0-T3; checker always runs | More precise: adds two-person approval and separates the model check from the human decision |
| AI accounts | Each AI account writes | AI accounts read-only; one applier account per department writes | One write credential to guard per department; attribution kept in the change record and version label |
| GPU hardware | "Two servers, 4 x 48 GB or 2 x 80 GB", DL380a Gen11 mentioned | DL380a Gen12 with 8 x RTX PRO 6000 for the pilot, H200 NVL for scale-out | The DL380a Gen11 is not listed for either card, and the brain model needs about 4 x 96 GB |
| Forge provider path | Forge's OpenAI translation | Anthropic-compatible path first, OpenAI translation as tested fallback | vLLM serves `/v1/messages` natively and documents Claude Code against it; this avoids four losses I found in Forge's translation. My section 9 adds what the research missed: on this path Forge strips only two Anthropic-only fields, so structured output needs a fallback |
| Harness fallback | Extend Forge's own loop | Kept ahead of OpenHands | It reuses Forge's policy, audit and metering; OpenHands would add a second sandbox system |
| Model picks | Families, "bake-off decides" | Named picks (section 7), still confirmed by bake-off; family rule for the checker made explicit | Current web-verified line-up; the three small Qwen models share a family, so the rule had to be stated |
| Audit | Append-only event table | Hash chain in the pilot; signed checkpoints to write-once storage from Phase 2. Per-agent signing keys dropped; RFC 3161 time-stamps only with an internal authority | A hash chain is nearly free and makes tampering evident. Keys the service holds on a bot's behalf prove nothing extra |
| Editor edition and test | Enterprise needed because of a 20-connection cap; test against Collabora | Community edition is usable in the pilot; Enterprise + Cluster at 100 users; test against Collabora, smoke-test Euro-Office | The cap was removed in 9.4. Collabora is the genuinely different engine; Euro-Office shares ONLYOFFICE's code |
| PDF and OCR | pypdfium2 or PyMuPDF, Docling; OCR by bake-off incl. ABBYY | pypdfium2; three named readers; ABBYY only if they fail | PyMuPDF's licence; Docling documents no Persian or Arabic support |
| Timeline | Phase 0 in 2-3 weeks, pilot 8-12 weeks | Phase 0 six weeks, pilot to month 5 | The gold set and hardware lead time set the pace |
| Added from research | - | Human-edit capture, canaries, sampling, workbook rules R1-R9, table schemas in a standard format, Superset in Phase 2 | Each closes a gap in v1 |
| Not adopted from research | - | Temporal, Langfuse in the pilot, per-agent signing keys, gVisor in the pilot | LiteLLM logs already give tokens per task; the firewall already closes egress |

---

## 14. Verified facts, and what is still unverified

**Now verified (web, 12 December 2026), replacing "verify" items in design-v1:**

- ONLYOFFICE Community has no 20-connection limit since 9.4 (May 2026). Enterprise is priced from $33 per connection per year. Docs 10.0 shipped in October 2026.
- Nextcloud is at 35.0.4; team-folder ACLs, the lock API and file webhooks exist as described; webhook delivery defaults to a 5-minute timer.
- Univer's xlsx import and export need its commercial server.
- MinIO Community is archived; Ceph RGW offers versioning, Object Lock and notifications.
- vLLM 0.35 serves an Anthropic-compatible `/v1/messages` endpoint and documents Claude Code against it.
- openpyxl is still at 3.1.5 (June 2024).
- HPE lists H200 NVL for the DL380a Gen12 and DL385 Gen11, not for the DL380a Gen11.
- lakeFS changed licence in September 2026. Office Online Server ends support on 31 December 2026.
- The UAE tax registration number has no public check-digit algorithm.

**Still unverified; confirm before spending money or depending on it:**

1. HPE configurator: maximum RTX PRO 6000 and H200 NVL per DL380a Gen12, power supplies, and GPU and server prices (street prices are from May-September 2026).
2. Model names, sizes, licences and scores (GLM-5.3-Flash, DeepSeek V4.1 Flash, Qwen4, Qwen3.8, Qwen3-VL, PaddleOCR-VL-1.5) on their official model cards; GLM's licence in particular.
3. Persian and Arabic quality of every model, and Persian tool calling: no benchmark exists; the gold set is the only evidence.
4. Whether the Agent SDK inside Forge behaves like the Claude Code command-line tool against vLLM's Anthropic endpoint (tool calls, streaming, reasoning blocks), and what that endpoint does with structured-output and token-count requests.
5. The meaning of the harness's context-window settings; their names are present in the pinned binary, their behaviour is untested.
6. Tokens per task and the prefix-reuse rate, on which GPU sizing rests.
7. Editor fidelity on the company's workbooks; Jalali and Hijri display in any web editor.
8. Reader accuracy on real Persian and Gulf business documents.
9. LibreOffice support for newer Excel functions (LAMBDA family) and Aspose.Cells fidelity.
10. Nextcloud Enterprise, ONLYOFFICE Cluster and LiteLLM enterprise pricing and terms; whether a Nextcloud version label can be set through the API.

---

## 15. Vocabulary

| Term | Meaning |
|---|---|
| Desk | One department's unit: its folders, its AI team, its rules, its approvers |
| AI employee | A Forge bot with a role and a read-only library account |
| Book | A workbook maintained over time |
| Document | A source PDF or scan; never altered once filed |
| File card | A workbook's registered structure: sheets, headers, column types, input ranges, check cells, control totals, calendar, currency, tier |
| Change set | A proposed bundle of cell and file operations with evidence, applied only after its checks and approvals |
| Citation | Where a value came from: document hash, page, box, text as written |
| Finding | A discrepancy found by a declared check |
| Decision | Something waiting for a person |
| Gold set | The company's own documents and workbook tasks with confirmed answers; the acceptance gate |
| Canary | A deliberately wrong change planted in a review queue to measure reviewer attention |

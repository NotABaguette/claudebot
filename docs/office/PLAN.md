# Forge Office: engineering plan, revision 4: one-package edition

Revision 4, 12 December 2026. **In force.** It replaces the order of work of revision 3, which follows below unchanged and is now the enterprise path (phase 3). `DESIGN.md` still holds for the workbook model (section 3), the safety model (section 4) and the three languages (section 6). Its decisions 1 ("adopt a file platform") and 2 ("staff never log into Forge") are postponed to phase 3 by the owner's direction.

**The owner's direction (12 December, verbatim).**

1. "How about we have a full suite working as one package for now, with the option of external NextCloud and more for when we want to scale into the whole enterprise. Also PDF Ingest, we can also work on it later or while we test the current full Office suite and Desk suite."
2. "later after my department have tried and we fixed the bugs and added necessary features and proper feedback, we can then scale into full external images and services for NextCloud and such then deploy enterprise"
3. "my new server is airgapped on local enterprise servers. so a windows script that will fetch the newest updates, push to server via SSH and does everything there for updates and migrations would be perfect (I'm on windows)"

**Where revision 3 stands (read from the tree).** Merged: P00, T0, T1, N1-N3, X1-X6, W1-W3, W8, L1, S1 (migrations 0001-0005), S2, S3, P1 (parked). Present in `server/src`: F1, F2, F6-F9 (private MCP address, context window, team budget, Desk preset, desk skill, data libraries); F3-F5 were not re-checked for this revision. Not started: W4-W7, W9, DK1, DK2, C1-C4, A1, M1, B1, K1, H1, NC1, NC2, P2, P3, R0-R5 (`office/review` holds only generated types), G1, V1-V3, Q1, E1, D1.

## R4.1 Rollout in three phases

| Phase | What | Exit |
|---|---|---|
| 1. Pilot | The one package on the owner's air-gapped server, used by the owner's department: desks, file library, workbook models, AI employees that propose, people who view and approve in the web app | E1-lite and U3 green; the department works on its own workbooks |
| 2. Feedback and fix | The same package, updated from the owner's Windows PC. Bugs and missing features arrive through the in-app feedback button and the owner's health screen. The PDF side track (P2, P3) may run here | The owner's call. Suggested: four weeks with no proof failure, no open blocking feedback item, a restore test passed |
| 3. Enterprise scale-out | External services: Nextcloud, ONLYOFFICE, Keycloak with AD, separate images and worker hosts, NAS (revision 3: NC1, NC2, DK2, D1, I1-I9). Pilot data moves with MG1 (R4.7), without loss | Revision 3 go-live (I8) |

Phase 2 depends on things that must exist on day one of phase 1, so they are pilot packages: the feedback button and the owner's lists (FB1), usage and error logging the owner can see (FB1), the offline update with backup first and automatic rollback (U1-U3), and backup and restore so pilot data survives every upgrade (U2).

## R4.2 What the one package is

One bundle file, one install command, one address, one backup. Target: a single Linux server with no internet.

```
browser --HTTPS--> caddy --> forge-server :8787    web app /app (with the Office area), bots, teams, MCP hub
                                  |  /office/api/*  (forwarded, F12)
                                  v
                             desk-api :8790         Desk HTTP API, live stream, MCP server for bots (/mcp)
                                  |
   desk-worker (model steps, Forge bridge)      desk-recalc (onboarding, impact analysis, apply; LibreOffice; no route out)
                                  |
   postgres 16      library folder (disk or NAS mount)      evidence folder      backups folder
forge-server --> host Docker --> team machines (forge-workspace)        forge-server, desk-worker --> the owner's vLLM / LiteLLM
```

| Service | Form | Notes |
|---|---|---|
| `caddy` | image | TLS with Caddy's internal CA or a company certificate; the only published port (443) |
| `forge-server` | image: Node 22, built web app, Docker CLI | Uses the host Docker socket; `/srv/forge` is mounted at the same path so team-machine bind mounts resolve |
| `desk-api`, `desk-worker`, `desk-recalc` | one image `forge-office-desk`: Python 3.12, the `desk` package with locked dependencies, pinned LibreOffice (from `office/desk/docker/recalc-lo.Dockerfile`), fonts | `desk-recalc` runs every job that opens a workbook (kinds `workbook.onboard`, `change_set.validate`, `change_set.apply`, `library.sweep`) on a network that reaches only PostgreSQL. `desk-worker` runs the jobs that call the model gateway or Forge |
| `postgres` | image `postgres:16` | Roles `desk_app` and `desk_worker` from S1; login roles and passwords are created at install |
| `forge-workspace` | image | The team machine. Loaded from the bundle, never built on the server |
| Model gateway | not bundled | `OFFICE_MODEL_BASE_URL`, key and aliases in `/etc/forge-office/office.env`, used by Forge (`MODEL_BASE_URL`, `FORGE_ALLOW_PRIVATE_PROVIDER=1`) and by L1's allowlist |

**Decisions.**

1. **Docker Compose, everything as images** (`office/deploy/compose.yaml`, project `forge-office`, every `image:` a local tag with `pull_policy: never`). On an air-gapped server a checksummed set of images is the one thing that installs the same way every time, and it rolls back by tag. Forge therefore moves from `install.sh` plus systemd into an image for this edition; `install.sh` and forge-updater stay for internet-connected installs and are not used here. Risk, settled first in U1: Forge managing team machines through the host socket from inside a container. Fallback: Forge as a prebuilt tarball (Node runtime, `dist`, `node_modules` built for the server's architecture) under the existing systemd unit, still delivered in the bundle.
2. **Nothing reaches the internet** at install, update or run time: no apt, pip, uv, npm, `docker pull`, CDN font, licence check or telemetry. Fonts (Inter; Vazirmatn for Persian and Arabic) are in the web build and the desk image. F13 turns off the Forge features that call out. U3 proves it with egress denied.
3. **Built-in file library: a folder, with versions, locks and ETags kept by the Desk service.** `LocalLibrary` implements the existing `LibraryClient` and `LibraryProvisioner` protocols (`desk/interfaces.py`); the Nextcloud client (NC1, NC2) is the second backend in phase 3. A plain folder tree with real file names, because the department works in desktop Excel: IT can share the same folder over SMB and the sweep (LB2) records what people save. Nextcloud now would add three services and a second sign-in for a one-department pilot.
4. **Built-in users and roles** behind a new `Identity` protocol: `LocalIdentity` now (accounts, argon2id hashes, sessions, local groups), `OidcIdentity` (Keycloak federating AD) in phase 3. Each person gets an internal subject id (`usr_...`) at creation that never changes; external identities are linked to it later. Approvals and the audit chain store that id, so they never need rewriting, which a hash-linked chain would not survive.
5. **Live view: a built-in read-only workbook viewer in the web app. ONLYOFFICE is not in the pilot.** (a) The owner wants to see a proposed change and decide; that needs overlays only our own viewer can draw: changed cells, totals that moved, before and after. (b) Every office editor rebuilds the whole file on save (`DESIGN.md` section 4, rule 3), so an editor would be a second write path to fence. (c) It is a heavy service with its own callbacks and sessions. People keep editing in desktop Excel (download and upload, or the shared folder). The viewer shows cells, number formats, merged cells, RTL sheets and formulas; it does not draw charts, pivots or images, says so, and always offers Download. ONLYOFFICE arrives with Nextcloud in phase 3 as an "open in editor" link; the viewer stays for review.
6. **One calculation engine in the pilot** (LibreOffice). Aspose.Cells stays behind `Recalculator`; W8 already takes a list of engines and records one that is absent.
7. **Autonomy is a simple setting.** Per workbook: `shadow` (proposals are shown, never applied) or `assisted` (every change needs a person; the default once the model is confirmed). No T0 or T1 auto-apply, no Batch, no Auto.
8. **Dev mode on a Mac.** `office/dev/run.sh`: PostgreSQL in Docker, Desk API and workers under `uv run`, LibreOffice.app (X3 already runs there), Forge with `npm run dev` and `FORGE_RUNTIME=local`, the L1 fake gateway. Anything produced with the fake gateway is plumbing only and is labelled so.

## R4.3 Where the review UI lives

**Inside Forge's web app, as an Office area**: `server/web/src/office/`, routes under `/app/office/...`, built as its own chunk. One address and one build; it reuses `ui/kit.tsx`, `styles/app.css`, TanStack Query, the drop zone, the content security policy and the PWA shell; there is no second app to package or sign into.

**It does not reuse Forge's sign-in.** Forge has one operator token (`src/websession.ts`): whoever holds it controls every bot and setting, and it names no person. Approvals need named people and separation of duties, which S1 enforces per subject id. So:

- The Office area signs in with the Desk `Identity` (user name and password) and gets its own cookie, `__Host-office_session`. Its calls go to `/office/api/v1/*`, which Forge forwards to the Desk API (F12) without reading or adding credentials. Same origin, so Forge's CSP is unchanged.
- Forge's operator screens (Chat, Teams, Automations, Settings) stay behind the operator token. A person without it sees only Office. The owner holds both.
- Colleagues reach the AI team through Office ("Ask the desk" creates a work item), not through Forge chat.

**R0-R5** are folded into FW0-FW5: R0 to FW0, R5 to FW1, R4 to FW3, R1 and R2 to FW4, R3 to FW5 (without the metrics screen); FW2 (the viewer) is new. `office/review/` is retired: FW0 moves its type generator to `server/web/scripts/` and removes the folder. AG Grid is not added; the grid is a virtualised table. Tests: Vitest with jsdom for `web/src/office/**` (`cd server && npx vitest run -c vitest.web.config.ts`) against handlers built from `office/contracts/examples`; Playwright only in E1-lite.

## R4.4 Work packages

Revision 3 section 1 applies to every package (scope, frozen contracts, tests first, no network, data integrity, three languages). Added rules:

- **Seams.** Code in `desk/api`, `desk/pipeline` and `desk/mcp` imports only the protocols and gets backends from `desk/runtime.py` (`library()`, `identity()`, `recalculators()`, `model_client()`, `queue()`, `evidence()`), chosen by `DESK_LIBRARY`, `DESK_IDENTITY`, `DESK_ENGINES`. A test fails on any direct import of `desk.library.local` or `desk.identity.local` outside `runtime.py`.
- **No shared files inside a wave.** `desk/api/app.py` includes every `desk/api/routes_*.py` that exposes `router`; workers register job handlers with `@job("<kind>")` in their own `desk/pipeline/*.py`; each Office screen has its own strings file (`office/i18n/<screen>.<lang>.json`). Only S4 writes migrations; a later schema need goes to the coordinator as 0007.
- **Stateless and portable.** No absolute file-system path in a row, event or response (only `LibraryPath`); no state held in a process between requests or jobs; ids (`fil_`, `fv_`, `usr_`) never change.

| ID | Package | Wave | Depends on |
|---|---|---|---|
| P01 | Contract 1.1.0 | 1 | - |
| S4 | Schema for the one package (migration 0006) | 1 | S1 |
| W4 | Structure discovery (as revision 3) | 1 | X1, N1-N3 |
| W7 | Model store, versions, model diff (as revision 3) | 1 | S1, S3 |
| DK1 | Desks, roles, policies (as revision 3; local groups for AD groups) | 2 (1 if a fifth worker is free) | S1 |
| ID1 | Identity, local backend | 2 | P01, S4 |
| LB1 | Library, local backend | 2 | S4 |
| W5a | Links from lookup formulas and validation lists | 2 | W1, W4 |
| W6a | Rule miners, single-version kinds | 2 | W2, W3, W4 |
| F12 | Forge: Office gateway | 2 | - |
| F13 | Forge: offline mode | 2 | - |
| FW0 | Office area shell, sign-in, three languages, RTL | 2 | P01 |
| U1 | Offline bundle builder and images | 2 | - |
| A1a | Desk API core: sign-in, admin, events, live stream | 3 | ID1, S3 |
| W9-lite | Onboarding and re-modelling | 3 | W4, W5a, W6a, W7, W3, X5, LB1 |
| C1 | Change sets: preview, propose, validate, tier | 3 | S1-S3, X2, X5, X6, W8, W7, DK1, LB1 |
| FW1 | Screens: desks, library, upload | 3 | FW0 |
| FW2 | Screen: workbook viewer | 3 | FW0 |
| U2 | Server updater, backup, restore | 3 | U1 |
| A1b | API: desks, library, viewer data | 4 | A1a, DK1, LB1 |
| A1c | API: workbooks, change sets, decisions, findings, audit | 4 | A1a, W9-lite, C1 |
| C2 | Checker step | 4 | C1, L1 |
| C3-lite | Decisions and approvals | 4 | C1, DK1 |
| C4-lite | Apply and revert | 4 | C1, LB1, X5 |
| M1-lite | MCP server and checkout | 4 | C1, W7, LB1, A1a |
| FB1 | Feedback, usage and error logging | 4 | A1a, FW0 |
| FW3 | Screens: workbooks and model | 4 | FW0 |
| FW4 | Screens: decisions inbox and change review | 4 | FW0, FW2 |
| U3 | Windows script and air-gap test | 4 | U2 |
| BR1 | Forge bridge and desk team | 5 | M1-lite, C1, F12 |
| LB2 | Library sweep and human-change capture | 5 | LB1, X4, W2, W7, W9-lite |
| FW5 | Screens: findings, activity, AI staff, admin | 5 | FW0, FB1 |
| SD1 | Synthetic demo desk | 5 | A1b, W9-lite |
| E1-lite | End-to-end test of the package | 6 | all above |
| MG1 | Enterprise migration tool | phase 3 | NC1, NC2, `OidcIdentity` |

### Wave 1

**P01 Contract 1.1.0.** Paths: `desk/types.py`, `desk/contractgen/`, `desk/interfaces.py`, generated `office/contracts/*`, an accepted entry in `CHANGES.md`. Adds the routes of R4.5 with their types; the `Identity` protocol (`authenticate(username, password)`, `session_create`, `session_resolve(cookie) -> Session{sub, groups, display_name, locale, is_admin}`, `session_revoke`, `get(sub)`, `search(q)`, plus admin calls only the local backend offers); id prefixes `usr_`, `grp_`, `fbk_`; "people are internal subject ids" in place of "Keycloak subject ids"; `nc_file_id` documented as the library's node id for any backend; event types `feedback.created`, `system.updated`, `system.migrated`; reason `not_in_this_edition`. Rules on every entry under "Proposed" in `CHANGES.md` (the merged packages left non-blocking proposals there): accepts what the pilot needs, at least S1 change 3 (`work_items`) and W8 change 1, and marks the rest as waiting. Acceptance: generators in sync; one valid and one invalid example per new type; no MCP tool gains a write; the parameter test (security rule 7) passes with a sheet addressed by index and a range by pattern.

**S4 Schema 0006.** Paths: `desk/store/models.py`, `migrations/versions/0006_one_package.py`, tests. Tables: `users`, `user_sessions`, `groups`, `group_members`, `identity_links` (subject, provider, external subject); `library_nodes` (the integer id stored in `nc_file_id`, parent, name, kind, sha256, size, mtime), `library_versions`, `library_locks`, `library_acl`; `work_items`, `checkouts`, `employee_tokens` (hash only), `desk_secrets` (encrypted with `DESK_SECRET_KEY`); `feedback`, `client_errors`, `usage_events`, `system_state`. Three NOLOGIN roles: `desk_identity`, `desk_library`, `desk_ops`; `desk_app` and `desk_worker` get nothing on identity and library tables. `work_items`, `checkouts`, `employee_tokens` and `desk_secrets` are desk-scoped with RLS like S1. Acceptance: applies, rolls back and re-applies; models equal the migrated schema; a member of desk A reads no work item, checkout or secret of desk B; `desk_app` cannot read a password hash or a session; S1's suites still pass.

**W4** and **W7**: as revision 3 (section 6), with its paths and acceptance unchanged.

### Wave 2

**DK1**: as revision 3; role principals are users or local groups; thresholds as specified; `approval_policy` feeds C3-lite.

**ID1 Identity, local backend.** Paths: `desk/identity/{base,local}.py`, `desk/cli/admin.py`, `tests/identity_conformance.py`. argon2id; at least 12 characters; ten wrong attempts per address in 15 minutes then a wait; sessions are 32 random bytes with only the SHA-256 stored, 12 hours idle and 7 days at most; `desk admin create-user [--admin]`, `reset-password`, `disable`. An instance admin manages accounts and sees feedback and health, and sees a desk's content only as a member. Acceptance: the conformance suite (which `OidcIdentity` must later pass); a disabled user's sessions stop at once; hashes and cookies never appear in logs or the API; `acting_as` receives exactly the session's subject and groups.

**LB1 Library, local backend.** Paths: `desk/library/local.py`, `desk/library/provision.py`, `tests/library_conformance.py`. Root `DESK_LIBRARY_DIR`, one top folder per desk with `Inbox/ Books/ Documents/ Reports/ Archive/`. Current files are plain files; every version's bytes are also kept by hash under `<root>/.desk/versions/` (write-once). ETag is the content's SHA-256. `upload(path, data, if_match_etag)`: row lock on the node, compare, write a temporary file beside the target, fsync, `os.replace`, record the version; a stale ETag raises `LibraryConflict`, a foreign lock `LibraryLocked`. `editing_sessions` returns 1 when an Office owner file `~$<name>` sits beside the file or a person holds a lock. `resolve_in_folder` uses the real path and refuses symlinks. `notify` writes an in-app notification. `user_folder_access` answers from `library_acl`. Acceptance: revision 3's NC1 behaviours against a temporary directory (stale ETag, foreign lock, lock-write-unlock makes exactly one version, read-only principal cannot write); ten concurrent uploads with one ETag give one winner; a kill between write and rename leaves the old file intact; Persian and Arabic names round-trip in NFC; path escapes refused.

**W5a Links.** `desk/model/links.py`: the formula-lookup and validation-list sources of revision 3's W5. Value inclusion is deferred. Acceptance: T1 links of those two kinds found; the orphan supplier code is the link's exception.

**W6a Rule miners.** `desk/model/miners/`: `row_arithmetic`, `total_coverage`, `formula_uniformity`, `unique`, `sequence`, `referential`, `required`, `check_cell`. Acceptance: revision 3's W6 acceptance for these kinds (the hard-coded cell and the short `SUM` range are exceptions; no arithmetic rule on random numbers).

**F12 Forge: Office gateway.** Paths: `server/src/office.ts`, one route in `src/index.ts`, `FORGE_DESK_URL` in `src/env.ts`, `test/office.test.ts`. Forwards `/office/api/*` to the Desk API: public route (the Desk API authenticates), streamed both ways (uploads up to `OFFICE_MAX_UPLOAD_MB`, default 100; server-sent events unbuffered), a fixed header allowlist. It never forwards `Authorization` or Forge's own cookie, and passes only the Office cookie in either direction. Acceptance: an Office session gives no access to any Forge route and the reverse; an event stream arrives chunk by chunk; an oversized upload is refused while streaming; Desk down gives a plain 502.

**F13 Forge: offline mode.** `FORGE_OFFLINE=1`: packs, web search, Telegram, push, OAuth to public hosts and every default call to a public host are off or refused, and the provider must be a private address. First task: list every outbound host in `server/src` and record it. Acceptance: with a resolver that fails every public name the server starts, a run against the fake gateway completes, and no public connection is attempted.

**FW0 Office shell.** Paths: `server/web/src/office/` (`OfficeApp.tsx`, `api.ts`, `session.tsx`, `i18n/`, `components/`), the route and nav entry in `web/src/App.tsx`, `server/vitest.web.config.ts`, `server/web/scripts/gen-types.mjs`. Sign-in form; navigation (Decisions, Changes, Workbooks, Library, Findings, Activity, AI staff, Desk settings, Admin); English, Persian and Arabic with a mirrored layout scoped to the Office root; shared `Amount`, `DateValue` (Gregorian, Jalali, Hijri), `RuleSentence`, `useLiveStream`, a slot for the feedback button; a "synthetic data" banner for demo desks. Acceptance: language switch flips direction; a mixed-direction row renders correctly; without an operator session only Office is reachable; every request stays on the app's origin.

**U1 Offline bundle builder and images.** R4.6.

### Wave 3

**A1a Desk API core.** Paths: `desk/api/{app,deps,routes_auth,routes_admin,routes_events}.py`, `desk/worker.py` (the job runner with `--kinds`). Cookie session, `x-forge-csrf` plus Origin check on every write, `acting_as` per request, 404 for non-members, events with cursor replay read from the database (any replica can serve it), `admin/busy` and a maintenance flag that stops job claims. Acceptance: contract tests for its routes; the stream replays from a cursor after a restart; a write without the header or with a foreign Origin is refused.

**W9-lite Onboarding and re-modelling.** `desk/pipeline/onboard.py`. Job `workbook.onboard`: structure, tables (W4), links (W5a), graph (W3), rules (W6a), engine self-test (X5), model version 1, findings for rule exceptions, one confirmation decision for the owner. Linked workbooks are matched by file name inside the desk's folders and shown for confirmation. On each new version: `rows_only` updates support; anything else holds AI writes to the affected tables and raises a drift decision. No model step in the pilot (rule sentences come from templates). Acceptance: `Purchases.xlsx` and `Logistics.xlsx` onboard through `LocalLibrary` with the manifest's tables, keys and the mined kinds; seeded faults of those kinds become findings; version 5 raises a drift decision; a corrupted workbook is read-only for AI.

**C1 Change sets.** As revision 3, with these limits: writes in one workbook per change set (linked workbooks are read for impact); tier T2 by default and T3 for a value at or above M2, more than 50 cells, any unresolved item, any inferred-rule warning or a checker disagreement; a `shadow` workbook stops at `shadow`. Base and linked files come from the library into a private directory; pre-image and proposed file (cached values injected) go to the evidence store; every move through `change_set_transition`. Acceptance: T1 scenarios S01-S08 and S10 reach the expected state with the manifest's impact report; S09, S11 and S12 are refused with their reasons; a set against a held table is refused; every state change is audited.

**FW1 Desks, library, upload.** `office/screens/{Desks,Library}/`: create a desk, roles for people and groups, thresholds, browse, drag-and-drop upload, download, versions. Acceptance: a member cannot edit roles; an upload over a file someone else changed meanwhile shows the conflict instead of overwriting; Persian and Arabic file names display and sort correctly.

**FW2 Workbook viewer.** `office/screens/Viewer/`: sheet tabs, a virtualised grid over cell windows from the API, merged cells, RTL sheets, formula on selection, dates in the chosen calendar; with a change set, direct cells and moved dependents are highlighted with before and after; refreshes on `file.version_added`. Acceptance: 200,000 rows scroll with bounded memory; the S01 overlay marks the appended row and the moved `Summary` cells; an RTL sheet is mirrored.

**U2 Server updater, backup, restore.** R4.6.

### Wave 4

**A1b** (`routes_desks.py`, `routes_library.py`, `routes_viewer.py`) and **A1c** (`routes_workbooks.py`, `routes_changesets.py`, `routes_decisions.py`, `routes_findings.py`, `routes_audit.py`): the routes of R4.5 over DK1, the library, W7, C1 and S1's functions. Viewer cells come from X1 for a stored version, or from the proposed file by hash. Acceptance: contract tests; a non-member gets 404 on every route; an upload with a stale `If-Match` gets 412.

**C2 Checker step.** As revision 3, with workbook cells and a person's instruction as the evidence (documents join with P3). With no `check` alias of another model family the checker is off, the screens say so, and nothing changes in tiering (everything already needs a person). Acceptance: no maker text in the request; same-family configuration is refused; a disagreement gives T3.

**C3-lite Decisions and approvals.** `desk/pipeline/decisions.py`: opens the change-approval decision when a set reaches `waiting_approval` (approvers from DK1, key figure for T3); acts through S1's `decision_approve`, `decision_close_approval`, `decision_resolve`, `decision_cancel`; a partial approval narrows the set and re-validates; kinds in the pilot: change approval, model confirmation, model drift, finding ruling, question from an AI employee. Delegation and escalation chains are deferred; an overdue decision raises a reminder event. Acceptance: revision 3's C3 rules, each tried through the API.

**C4-lite Apply and revert.** `desk/pipeline/apply.py` over `LibraryClient` only: stop flags; unchanged and not open, then lock, upload with `If-Match`, verify hash, prove against the pre-image (X5), label, unlock; locked or open, then wait and notify, never force; changed since proposal, then `stale` (re-base is deferred). Revert is a new change set with `restore_file`, approved like any other. Recovery for sets found in `applying`. Acceptance: one new version and a passing proof; a human upload between approval and apply gives `stale` and overwrites nothing; revert restores a file whose hash equals the pre-image; a failed proof restores the pre-image and raises an incident.

**M1-lite MCP server and checkout.** `desk/mcp/server.py`, `desk/api/routes_checkout.py`, mounted at `/mcp` in `desk-api`. The tool list equals `mcp_tools.json`; `get_extraction` and `desk_metrics` answer `not_in_this_edition`. One bearer token per AI employee; desk scope enforced; one-time checkout ids. Acceptance: as revision 3's M1 without the Nextcloud and extraction parts.

**FB1 Feedback, usage and error logging.** Paths: `desk/feedback/`, `desk/api/routes_feedback.py`, `server/web/src/office/feedback/`. A button on every Office screen: kind (bug, idea, question), text in any language, an optional pasted or attached screenshot (stored by hash in the evidence store), and automatically the screen, desk, change set, decision or file id in view, app version, language and browser. The owner's lists under Admin: feedback with status (new, planned, fixed in a named version, declined) and export; client errors (error boundary, unhandled rejections, 5xx answers); a usage table (route, person, desk, duration, status; never a payload); health (version, queue depth, dead jobs with their error, last backup, audit verification, disk). Services write JSON logs to a rotated volume. Acceptance: feedback sent from the change review screen carries that change set's id and appears in the owner's list; a thrown render error is recorded once with its screen; no workbook value, password or cookie appears in any log or export (a test greps for planted values).

**FW3 Workbooks and model.** Onboard button and progress; tables, columns, keys, links and rules with support and exceptions; confirm, reject, waive, "confirm all above a threshold"; drift view; dependents of a selected cell. Acceptance, on data from the T1 manifest: the confirm flow; drift acceptance; the dependents list shows the path into `Logistics.xlsx`; rule sentences render in Persian and Arabic with the workbook's own headers.

**FW4 Decisions inbox and change review.** "Waiting for you" ranked by tier and amount, live; the review screen shows the operations, checks and checker verdict, the direct diff, an Impact tab (dependents by workbook and sheet with before and after; rules newly violated, held, pre-existing; unresolved items), and opens the viewer with the overlay; approve, reject, per-cell accept; typed figure for T3; no approve control on one's own items. Acceptance: a newly violated confirmed rule is above the fold and blocks approval; keyboard-only approval; three languages.

**U3 Windows script and air-gap test.** R4.6.

### Waves 5 and 6

**BR1 Forge bridge and desk team.** `desk/desks/provision.py`, `desk/pipeline/bridge.py`. "Add AI team" on a desk: applies Forge's Desk preset (`POST /architect/apply`), creates one Connection per bot to `http://desk-api:8790/mcp` with that employee's token and `botIds`, approves its tools, creates one trigger, stores the ids and the trigger secret. Idempotent and resumable. Work items produce at most one batched trigger event per desk per minute; bots pull with `next_items`. The Desk service holds Forge's app token (one trust zone in this edition; separated in phase 3). Acceptance against a Forge dev server and the fake gateway: one call makes five bots, five scoped connections and one trigger; a rerun changes nothing; a scripted run calls `workbook_model` and `propose_change_set` through Forge's hub and the change set appears.

**LB2 Library sweep and human-change capture.** `desk/library/sweep.py`, `desk/pipeline/human_changes.py`. Every 2 minutes and on upload: files whose size or time changed are hashed; a new hash becomes a version by a person (the uploader, or "shared folder"); the version is diffed (X4), rules are checked, new violations open findings (a person is never blocked), W9-lite re-models, and waiting change sets on that file become `stale`. Acceptance: revision 3's H1 acceptance through `LocalLibrary`; a save over the shared folder is picked up within one sweep; an open `~$` file defers an apply.

**FW5 Findings, activity, AI staff, admin.** Findings with ruling; the file and desk timeline with the audit-chain verification result; AI staff with status, stop and resume and "Ask the desk"; Admin: users and groups, FB1's lists. Acceptance: one flow per action in three languages; Admin is invisible and refused to a non-admin; stopping an employee blocks its next proposal.

**SD1 Synthetic demo desk.** `desk seed-demo` creates the desk "Demo (synthetic data)" with the T1 workbooks and two demo users; every screen of that desk carries the banner; `desk remove-demo` removes it. Never created unless asked for. Acceptance: no screen, export or event of that desk lacks the synthetic label; removal leaves no row or file behind except the audit entries.

**E1-lite End-to-end test.** `office/dev/e2e/`: the Compose stack with real PostgreSQL and LibreOffice, a Forge server, the fake gateway, Playwright. On T1 fixtures: (1) the admin creates an owner and an approver; the owner creates a desk, uploads `Purchases.xlsx` and `Logistics.xlsx`, onboards and confirms the model; (2) the owner asks the desk to add a purchase line; a Forge run scripted through the fake gateway reads the model and proposes scenario S01 through the hub; (3) the impact report shows the supplier's `Summary` total, the supplier balance and the `Logistics.xlsx` cell moving, as in the manifest; (4) the owner, who gave the instruction, has no approve control and the API refuses them; the approver approves in the web UI; (5) the file in the library is the proposed file, the proof passes, the viewer shows the new row, `Logistics.xlsx` is untouched; (6) the audit chain verifies and the timeline names proposer, approver and both hashes; (7) revert restores the pre-image hash; (8) S02 is stopped by the row-arithmetic rule; (9) an upload between approval and apply gives `stale`; (10) feedback sent from the review screen reaches the owner's list. This proves plumbing on synthetic data, not accuracy.

## R4.5 API surface and tables

The browser calls `/office/api/v1/...`; the Desk API serves `/api/v1/...`.

| Area | Routes | Tables (S1 unless marked S4) |
|---|---|---|
| Sign-in (new) | `POST /auth/login`, `POST /auth/logout`, `POST /auth/password`, `GET /auth/sessions`, `DELETE /auth/sessions/{id}`, `GET /me`, `GET /directory` | `users`, `user_sessions`, `groups` (S4) |
| Admin (new) | `GET, POST /admin/users`, `PATCH /admin/users/{sub}`, `GET, POST /admin/groups`, `PUT /admin/groups/{id}/members`, `GET /admin/health`, `GET /admin/busy`, `POST /admin/maintenance`, `GET /admin/errors`, `GET /admin/usage`, `GET /admin/feedback`, `PATCH /admin/feedback/{id}`, `GET /admin/feedback/export` | S4 tables, `jobs` |
| Feedback (new) | `POST /feedback`, `POST /client-errors` | `feedback`, `client_errors` (S4) |
| Desks | `listDesks`, `createDesk`, `getDesk`, `updateDesk`, `setDeskRoles`, `attachFolder`, `detachFolder`, `setThresholds` | `desks`, `desk_members`, `desk_folders` |
| Library | `listLibrary`, `getFile`, `getFileTimeline`; new: `POST /desks/{d}/library/upload` (`If-Match` optional), `POST /desks/{d}/library/folders`, `GET /desks/{d}/files/{f}/content`, `GET /desks/{d}/files/{f}/versions` | `files`, `file_versions`; `library_*` (S4) behind `LibraryClient` |
| Viewer (new) | `GET /desks/{d}/files/{f}/sheets`, `GET /desks/{d}/files/{f}/sheets/{index}/cells?version=&range=&change_set_id=` (at most 5,000 cells) | `file_versions`, evidence store |
| Workbooks | `listWorkbooks`, `onboardWorkbook`, `getWorkbookModel`, `reviewModel`, `getModelDiff`, `getDependents`, `setAutonomy` (two levels) | `workbook_models`, `model_versions`, `model_rules`, `autonomy_levels`, `jobs` |
| Change sets | `listChangeSets`, `getChangeSet`, `getImpactReport`, `listCheckResults`, `revertChangeSet` | `change_sets`, `change_ops`, `impact_reports`, `check_results` |
| Decisions | `listDecisions`, `getDecision`, `actOnDecision` | `decisions`, `approvals` |
| Findings | `listFindings`, `getFinding`, `ruleOnFinding` | `findings` |
| AI staff | `listStaff`, `stopEmployee`, `resumeEmployee`; new: `POST /desks/{d}/team`, `POST /desks/{d}/requests`, `GET /desks/{d}/work-items` | `employees`, `forge_instances` (one row); `work_items`, `employee_tokens`, `desk_secrets` (S4) |
| Activity | `listEvents`, `streamEvents`, `getHumanChange` (with LB2); new: `GET /desks/{d}/audit/verify` | audit chain (S3), `human_changes` |
| Bots | MCP at `/mcp`; `GET /api/v1/checkouts/{id}/content` | `checkouts` (S4) |
| Answer `not_in_this_edition` | `listShadowComparisons`, `getExtraction`, `getCitation`, `getCitationCrop`, `getPageImage`, `getDeskMetrics` | unused until later: `extractions`, `extraction_fields`, `shadow_comparisons`, `eval_examples`, `mutation_runs`, `canaries`, `aliases` |

## R4.6 Offline bundle, update from Windows, backup

**U1 Offline bundle builder and images.** Paths: `office/deploy/compose.yaml`, `office/deploy/images/{forge-server,desk}.Dockerfile`, `office/deploy/caddy/Caddyfile`, `office/deploy/bundle/Build-Bundle.ps1` (PowerShell; runs on Windows with Docker Desktop and under `pwsh` on Linux CI), `office/deploy/bundle/manifest.schema.json`, `office/VERSION`, `.github/workflows/office-bundle.yml`.

- **Bundle** `forge-office-<version>/`: `manifest.json` (version, commit, build time, target OS and architecture, every file's size and SHA-256, image names and ids, Alembic head, Forge migration head, disk space needed, versions it can update from), `manifest.json.sig` (made with `ssh-keygen -Y sign`; the server pins the public key at first install), `images/*.tar` (`docker save` of `forge-server`, `forge-office-desk`, `postgres`, `caddy`, `forge-workspace`), `compose.yaml`, `bin/forge-office-update`, `docker/` (Docker Engine and Compose plugin packages for the target OS, for a first install), `RUNBOOK.md`, `CHANGELOG.md`. Python and Node dependencies are resolved from lock files at build time and live inside the images; nothing is resolved on the server. Files are cut into 256 MB parts, each with its checksum, so a copy can resume and unchanged images are skipped.
- **First task.** Show that `forge-server` in a container creates and drives a team machine through the host socket with `/srv/forge` at the same path; record the result, or switch to the tarball fallback of R4.2.
- **Acceptance.** The manifest validates and every checksum matches; on a clean Docker daemon with no network, loading the images and `compose up` reach healthy; no `image:` names a registry; the signature verifies and a changed byte is caught.

**U2 Server updater, backup, restore.** Paths: `office/deploy/server/forge-office-update` (bash, ShellCheck clean, bats tests), `office/deploy/server/selfcheck.py`. Layout on the server: `/opt/forge-office/releases/<version>/`, `/etc/forge-office/office.env` (mode 600), `/srv/forge-office/{pg,library,evidence,backups,logs}`, `/srv/forge`.

- **Commands.** `install <bundle>`, `update <bundle>`, `status`, `rollback`, `backup`, `restore <backup>`, `export-feedback`, `diagnostics`, and `migrate-enterprise` (phase 3, R4.7).
- **`update`, in order.** (1) Verify signature and checksums. (2) Check free disk against the manifest plus the backup size. (3) Set the maintenance flag and wait for idle: Forge `/status/busy` shows no run or busy chat, and Desk `/admin/busy` shows no running job and no change set in `applying`; after a time limit it stops unless forced. (4) Back up: `pg_dump -Fc`, Forge's SQLite by its backup call, the configuration, and hard-linked snapshots of the library, evidence and `/srv/forge`, with checksums. (5) Load images. (6) Stop services in order. (7) Migrate: Alembic to the manifest's head for Desk; Forge applies its own migrations at start. (8) Start. (9) Health checks and `selfcheck`: each database role connects, Alembic is at head, the audit chain verifies over its latest stretch and last checkpoint, the library root is writable, LibreOffice recalculates a bundled workbook to known values, the web app and the sign-in route answer; the model gateway being unreachable is a warning, since it is the owner's. (10) On any failure after step 4: previous images, restored databases and configuration, start, re-check, and report what failed. The library is not rolled back because nothing writes to it while services are stopped. (11) Clear the flag, append `system.updated` to the audit chain, print the report.
- **Backups** also run nightly from a timer the installer sets up; 14 are kept; `restore` checks every checksum first.
- **Acceptance.** A forced failing migration rolls back to a working previous version with the same row counts and the same audit-chain head; an update during a running job waits; `restore` onto an empty server reproduces databases, library and evidence by checksum; no secret is printed.

**U3 Windows script and air-gap test.** Paths: `office/deploy/windows/ForgeOffice.ps1` (Windows PowerShell 5.1 and PowerShell 7; only the built-in `ssh`, `scp` and `ssh-keygen`), `ForgeOffice.config.example.json` (host, port, user, key path, pinned host key, release source; no secret), `office/deploy/windows/tests/`, `office/deploy/test/airgap/`.

- **Commands.** `install`, `update`, `status`, `rollback`, `backup`, `feedback` (brings the feedback export and a diagnostics archive back to the PC, which is how phase 2 reports leave the air-gapped server), `migrate-enterprise`.
- **`update`.** Find the newest release (a CI-built bundle from the release artifacts, or build locally from the branch with `Build-Bundle.ps1`); verify signature and checksums; copy parts over SSH, skipping parts the server already has; run `forge-office-update update`; stream its report; exit non-zero on rollback.
- **SSH.** Key authentication only (`BatchMode=yes`); the host key is pinned in the script's own known-hosts file with `StrictHostKeyChecking=yes`; the script never asks for, stores or passes a password; on the server the account may run only `forge-office-update` through sudo.
- **Acceptance.** PSScriptAnalyzer clean; Pester tests for argument handling, checksum failure, resume after a cut copy and a host-key mismatch. End to end against a throwaway Linux machine whose outbound traffic is dropped and counted: first install, an update, a forced failing migration that rolls back cleanly, rollback to the previous version and backup-only all succeed, and the count of outbound attempts to any public address is zero.

## R4.7 Scale-out options kept open

| Seam | Interface | Pilot | Later | Switching requires |
|---|---|---|---|---|
| Library | `LibraryClient`, `LibraryProvisioner` | `LocalLibrary` | Nextcloud | NC1, NC2 passing `library_conformance`; per-desk read and applier accounts (DK2); MG1's files step |
| Identity | `Identity` | `LocalIdentity` | Keycloak with AD | `OidcIdentity` passing `identity_conformance`; `identity_links` filled; groups from token claims |
| Recalculation | `Recalculator`, `PrecedentTracer` | LibreOffice in `desk-recalc` | Aspose.Cells as second engine; a pool | Licence and the `recalc-aspose` image; `DESK_ENGINES=libreoffice,aspose` |
| Model gateway | `ModelClient` (L1); Forge provider settings | One address and aliases | LiteLLM in HA, more aliases | Configuration only |
| Queue and workers | `Queue` (`PgQueue`) | One `desk-worker`, one `desk-recalc` | Many, on several hosts | More replicas; the queue is already safe under concurrent workers |
| Evidence | `EvidenceStore` | Folder | S3 or Ceph | S2's copy tool, which verifies every hash |
| API and live stream | Stateless; sessions and events in the database | One `desk-api` | Two or more behind HAProxy | Configuration only |
| Editor | Link out from the viewer | None | ONLYOFFICE with Nextcloud | A compose profile, then the cluster |
| Forge | `forge_instances` | One, same host | Several | DK2 in full; a separate credential per instance |
| Database | Roles only | One PostgreSQL | Patroni | Dump and restore |

**MG1 Enterprise migration tool (specified now, built in phase 3).** `forge-office-update migrate-enterprise`, also reachable from the Windows script, only on explicit confirmation and only with a fresh backup. Pilot data must carry over without loss:

- **Files and versions.** For each file, every stored version is uploaded to Nextcloud in order and read back; its hash must equal `file_versions.sha256`. `fil_` and `fv_` ids stay; only `nc_file_id`, `nc_version` and `etag` take Nextcloud's values. Every version's bytes are confirmed in the evidence store first, so history does not depend on Nextcloud's retention.
- **Models, change sets, decisions, findings.** Same database, dumped and restored into the cluster; ids unchanged.
- **Audit chain.** Moved row for row; verified end to end before and after; `system.migrated` appended; checkpoints and the signing key move to IT's vault.
- **Users.** Internal subject ids stay. `identity_links` is filled by matching user names and e-mail against the directory; unmatched people and the mapping of local groups to AD groups are listed for the owner to settle before cut-over; local passwords are then disabled.
- **Evidence and Forge.** Evidence through S2's copy tool; Forge's database and `/srv/forge` copied to its new host and the registry updated.
- **Steps.** Plan (a dry-run report), copy, verify, cut over, and a window in which the pilot stack can be started again untouched.
- **Acceptance when built.** On the T1 six-version history: counts and hashes equal, the chain verifies, an approval made before migration shows the same approver after, and a pre-migration change set can still be reverted.

## R4.8 Deferred, and why

| Deferred | Why |
|---|---|
| P2, P3 (PDF readers, extraction, citations) | The owner's call: later, or as a side track during phase 2; no package in the first waves. P1 is merged and parked. Until P3, evidence is a workbook cell or a person's instruction. **Planned shape, from the owner's note** ("my LLM supports vision, so instead of OCR, you can just fit the images into it, or turn the PDF into pages and feed them into LLM. It is for later or whatever you want. It is an option."): the primary reader is the owner's local vision model (alias `vlm`) on pages rendered by P1 (deterministic, 300 DPI), not a separate OCR engine; ABBYY and Tesseract become optional adapters behind `Reader`. Where P1's gate passes, the text layer is the cross-check. **P3's hard requirement stands**: only words the rendered page shows reach a model as text; the vision reading of the page is that independent reading, and a text-layer word it does not confirm is dropped. Still open for P3: an image-only page has one reading, not two, so its fields need a second independent reading (another model family, a classic reader or a person) before they count as agreed. The same reader can serve images and PDFs dropped into a chat (`MODEL_VISION_TIERS` in Forge) |
| V1-V3, Q1 (learning capture and replay, shadow comparison and the autonomy ladder, mutation tests, canaries, metrics) | They measure production use, which starts with the pilot. The pilot has no autonomy above `assisted`, so nothing depends on them yet |
| G1 benchmark runners, F10 harness bench | They need the owner's GPUs and inform model choice, not the loop |
| K1 reconciliation | Needs documents (P3). Findings in the pilot come from model rule exceptions, human changes and the bots' `open_finding` |
| W5 value-inclusion links; W6 history and cross-workbook kinds (`status_transition`, `running_balance`, `cross_equality`, `date_order`, `status_domain`, `unit_consistency`) | The eight single-version kinds guard the common errors; the rest follow from phase 2 feedback |
| Multi-file writes, re-base, delegation and escalation chains, batch review | Each adds states to test; `stale` and re-propose is safe meanwhile |
| NC1, NC2, DK2 in full, `OidcIdentity`, ONLYOFFICE, Aspose.Cells, D1, I1-I9, high availability | Phase 3 by the owner's direction; every seam is in R4.7 |
| E-mail and Talk notifications, semantic search, Superset | Not needed for one department |

## R4.9 Decisions needed from the owner

| # | Question | Default if unanswered |
|---|---|---|
| 1 | The server's operating system and CPU architecture, and is Docker already on it? | Ubuntu 24.04 LTS, x86-64; the bundle carries Docker Engine for it. Any other system: IT installs Docker Engine 24 or later with the Compose plugin |
| 2 | An SSH account for updates | A dedicated account with key sign-in, allowed to run only `forge-office-update` through sudo; the owner sends its host name, port and the server's host key |
| 3 | The model gateway: address, key, model names, and is there a second model family for the checker? | One OpenAI-compatible address with aliases `fast` and `build`; no checker until a second family exists (every change needs a person either way) |
| 4 | Where the library lives, and may the department open it as a shared folder? | `/srv/forge-office/library` on the server's disk or a NAS mount; web upload and download from day one; the SMB share once LB2 is in. Backups go to a different disk or the NAS |
| 5 | The address people type, and its certificate | The server's LAN name with Caddy's internal CA, whose root IT installs on staff PCs; a company certificate replaces it at any time |
| 6 | Where bundles are built | CI builds a bundle per release and the Windows script downloads it; with Docker Desktop on the PC it can build locally instead |

## R4.10 Order of work

1. **Wave 1:** P01, S4, W4, W7 in parallel.
2. **Waves 2-6** as the map shows. Critical path: S4, LB1, C1, C4-lite, A1c, E1-lite; beside it W4, W6a, W9-lite. U1 to U3 run alongside from wave 2 and need nothing from the Desk code beyond a health route.
3. **Pilot install** when E1-lite and U3 are green and decisions 1-3 are answered.
4. **Phase 2** starts with the first feedback export. The PDF side track (P2, then P3) can start any time after wave 4.

---

# Forge Office: engineering plan for stage 0 and the first rollout

**Revision 3, kept in full as the enterprise path: phase 3 of revision 4 above. Where the two differ for the pilot, revision 4 wins.**

Revision 3, 12 December 2026. Companion to `DESIGN.md` (same folder). Each work package is sized for one coding agent. Packages in the same wave do not depend on each other and can run in parallel, each in its own git worktree.

## 1. Ground rules for every package

- **Scope.** Touch only the paths listed in the package. Anything else needs a note to the coordinator first.
- **Contracts are frozen after P00.** Schemas and interfaces live in `office/contracts/`. A package that needs a contract change proposes it in `office/contracts/CHANGES.md` and stops until it is accepted.
- **Tests first.** Python: `cd office/desk && uv run pytest -q`. Office web app: `cd server && npx vitest run -c vitest.web.config.ts`. Forge: `cd server && npx vitest run test/<file>` and `npm run typecheck`.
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

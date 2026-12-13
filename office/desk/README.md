# desk

The Desk service (Python 3.12, uv). See `office/README.md` for the layout and `office/contracts/README.md`
for the shared shapes.

```
uv sync                       # minimal: pydantic, pyyaml + dev tools
uv sync --extra xlsx          # add an area's dependencies (xlsx, pdf, db, api, mcp, llm)
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run python -m desk.contractgen [--check]   # regenerate office/contracts from desk/types.py
```

| Module | Owner | Content |
|---|---|---|
| `desk/types.py` | P00 | Wire contracts (pydantic). Frozen. |
| `desk/interfaces.py` | P00 | Protocols and internal value types between packages. Frozen. |
| `desk/contractgen/` | P00 | Generator of `office/contracts/*`; API routes; MCP tool list. |
| `desk/normalize/` | N1-N3 | Numbers, dates, identifiers, match keys, aliases. |
| `desk/xlsx/` | X1-X6 | Reader, fingerprint, patcher, recalculation, diff, proof, resolver, hygiene. |
| `desk/model/` | W1-W9 | Formula parser, rules, graph, discovery, links, miners, model store, impact. |
| `desk/pdf/` | P1-P3 | Ingest, text-layer gate, rendering, readers, consensus. |
| `desk/store/` | S1-S3 | Database models, queue, evidence store, audit chain. |
| `desk/nc/` | NC1, NC2 | Nextcloud client, provisioning, file events. |
| `desk/llm/` | L1 | Model client, steps, fake gateway. |
| `desk/desks/` | DK1, DK2 | Desks, roles, policies, provisioning. |
| `desk/pipeline/` | C1-C4, P3, H1, W9, B1 | Change sets, extraction, human changes, onboarding, apply, bridge. |
| `desk/ledger/` | K1 | Reconciliation and findings. |
| `desk/quality/` | V1-V3, Q1 | Capture, replay, shadow, autonomy, mutation, canaries, metrics. |
| `desk/api/` | A1, M1 | FastAPI implementation of `openapi.yaml`; checkout download. |
| `desk/mcp/` | M1 | MCP server exposing exactly `mcp_tools.json`. |

## Office slice: Nextcloud client, pipeline, ledger, MCP tools (`desk/nc`, `desk/pipeline`, `desk/ledger`, `desk/quality`, `desk/mcp`, `desk/api`)

`uv run python -m desk.api` serves /api/v1/health, /api/v1/ledger and the office_* MCP tools at /mcp (port 8790).
Settings: `DESK_TOKEN_SHA256_FILE` (or `DESK_TOKEN_SHA256`; without one every call is refused),
`DESK_LEDGER_PATH`, and for development only `DESK_NEXTCLOUD_URL` / `_USER` / `_ROOT` / `_PASSWORD_FILE` (in
production the account comes from Forge in the x-forge-nextcloud header).

Tests: `tests/test_office_*.py`. The live one runs against a real Nextcloud when `NEXTCLOUD_TEST_URL`,
`NEXTCLOUD_TEST_USER` and `NEXTCLOUD_TEST_PASSWORD_FILE` are set (office/dev/setup-nextcloud.sh prints them).

## S1 database schema and work queue (`desk/store/models.py`, `desk/store/queue.py`, `migrations/`)

SQLAlchemy 2 models for the 27 tables of PLAN S1 and Alembic migrations (`migrations/alembic.ini`;
`uv run alembic -c migrations/alembic.ini upgrade head` with `DESK_DATABASE_URL`, or
`desk.store.models.alembic_config(url)`), run as the schema owner:

- `0001_roles_and_audit_chain`: cluster roles `desk_app` (API acting for a person) and `desk_worker`
  (pipeline workers), both NOLOGIN without BYPASSRLS; S3's `migrations/s3_audit_chain.sql` applied byte for
  byte (sha256 pinned; S3 keeps owning it); both roles granted `desk_audit_writer`.
- `0002_core_schema`: the tables, generated from the models and frozen. Desk id on every table (exceptions,
  in `TENANT_EXCEPTIONS`: `desks` is the tenant, `forge_instances` is the cross-desk registry, `jobs.desk_id`
  may be NULL as `interfaces.Job` allows); references inside a desk are composite `(desk_id, id)` foreign
  keys, so a row can never point into another desk. CHECKs: contract id prefixes on every id column, status
  and kind domains taken from `desk.types`, mutants never reach approval, eval examples production only.
  Money and exact numbers `NUMERIC`, times `timestamptz`, no float column anywhere.
- `0003_rls`: row-level security on all 27 tables. `desk_app` sees and writes only desks the acting user
  belongs to, directly or through a directory group; `desk_worker` sees only the desk it serves
  (`as_service`) and every queue job. Only owners change members, folders, autonomy and the desk row;
  desks are created with `desk_create()` (creator becomes owner). Canaries and mutation runs have no app
  privilege at all; the T3 key figure is not readable by the app (column privilege) and is compared by
  `decision_figure_matches()`. Separation of duties: trigger `approvals_enforce` copies the change set's
  maker, on-behalf-of person and instruction givers (`instruction_by`, a generated column over
  `instructions[].by`) onto each approval and refuses any of them as approver; CHECK
  `separation_of_duties` refuses it again; the app may approve only as the acting user; approvals are
  insert-only; a change set's maker, on-behalf-of, instructions and desk are frozen after proposal.
- `0004_authz`: authorization inside a desk, so `desk_app` cannot get round it with hand-written SQL.
  - Decisions: the app may only set `delegated_to_id` on an open decision (column grant; delegation gives no
    database authority). Decisions close only through SECURITY DEFINER functions: `decision_close_approval(id)`
    counts valid approvals (approver role recorded at approval, separation of duties re-checked, typed figure
    for T3) against the tier (`approvals_required`, at least 1; T3 at least 2 unless single-approver mode; one
    from a second approver when required); any valid reject wins, then partial; on `approved` it moves the
    change set to `approved`. `decision_resolve(id, option_id, value, note)` for the other kinds with the
    roles of `desk_decision_resolver_roles(kind)` (model confirmation and drift: owner; finding ruling,
    disputed reading, filing ambiguity: owner, approver, second approver; question, shadow disagreement: any
    role). `decision_cancel(id, note)`: owner. Trigger `decisions_guard` refuses protected-column changes
    from the app even if a grant were widened, a decision created closed, a worker closing a change approval
    directly, any change to approval requirements after creation, and any change to a closed decision.
  - Change sets: the app has no INSERT/UPDATE. State moves only through `change_set_transition(id, to)`
    (worker, its desk) along the contract graph plus `waiting_approval -> validating` (partial approval) and
    `validating -> approved` for T0 only; `-> approved` after review needs the change-approval decision
    closed as approved. Trigger `change_sets_guard`: no direct state change, a new set starts as draft or
    validating, `purpose` and `shadow` fixed, tier fixed once validation finished.
  - Other tables formerly writable by any member: pipeline output is read-only for the app (`files`,
    `file_versions`, `workbook_models`, `model_versions`, `extractions`, `extraction_fields`, `change_sets`,
    `change_ops`, `impact_reports`, `check_results`, `human_changes`, `aliases`, `shadow_comparisons`,
    `eval_examples`). Role policies with column grants: `employees.stopped` by owner or AI supervisor;
    `model_rules` review by the owner as themself; `findings`: no INSERT by people (pipeline and AI
    employees only; `Finding.source` has no person value), owner/approver/second approver rule on them. Desk owners edit only `name`, `description`,
    `thresholds`, `settings` (not `single_approver`, quotas, state, Forge or library accounts). Roles are
    added only by `desk_grant_role(desk, kind, principal, role, display_name)`: an owner, never to themself
    or to a group of their own session (`added_by_id` is the owner); owners may still remove members.
  - Approvals: insert policy and `approvals_enforce` require `approver` or `second_approver` (or `owner` on a
    single-approver decision), directly or through a group; a holder of `owner` never approves outside single-approver
    mode. The trigger records `approvals.approver_role` and `approver_group` (the granting group, NULL for
    the user's own row) and copies `single_approver_mode`; at close an approval counts only if that
    membership row still exists and the approver has not become an owner. `typed_figure_ok` is not insertable by the app: `decision_approve(id,
    verdict, typed_figure, cell_verdicts, comment)` checks the figure against the hidden one.
  - Jobs: the app inserts only `desk_id, kind, payload, priority, dedupe_key, run_after`, only kinds in
    `desk_person_job_kinds()` (the one list: `workbook.onboard`, `change_set.revert`, `decision.acted`,
    `folder.index`), priority >= 5, `run_after` from now to one day ahead, dedupe keys
    `<kind>:<acting user>:...` (never a server key). **Workers re-check authority instead of trusting the payload**: a person's job carries
    ids only; the worker reloads the rows and re-checks the person's role and the object's state (e.g. a
    revert job checks the change set is `applied` and the requester may revert) before acting.
  - `desk_caller_kind()` lets the invoker triggers tell `app`, `worker` and `owner` (superuser or schema
    owner, including the SECURITY DEFINER functions): the schema owner must never be granted `desk_app` or
    `desk_worker`.
- `0005_approval_gate`: approval cannot be skipped by sending a change set back to validation and
  re-tiering it. `waiting_approval -> validating` only after the set's change approval closed as
  `partial` (C3: the set narrows and re-validates) with none open; `change_sets.tier_floor` (the highest
  tier ever assigned, kept by `change_sets_guard`) and the tier never goes below it; the T0 shortcut
  `validating -> approved` is refused for any set ever above T0 or ever sent for approval.

Identity: `acting_as(engine, sub, groups)` / `set_actor(conn, ...)` set the acting user for one
transaction only (`set_config(..., true)`), from the authenticated session, never from bot input; no actor
means no rows. `as_service(engine, desk_id)` scopes a worker transaction.

Queue (`PgQueue`, implements `interfaces.Queue`): `enqueue(kind, payload, desk, priority, dedupe_key)`
(dedupe by a unique partial index over active jobs per desk), `claim(kinds, worker, lease_s)` with
`FOR UPDATE SKIP LOCKED` (priority 0 first, then oldest), `heartbeat`, `complete`, `fail(retry_in_s)`
(explicit delay or exponential backoff, `dead` after `max_attempts`, `permanent=True` for `failed`),
`park(until|event)` (no attempt used) and `signal(event, desk)`. A running job whose lease expired is
reclaimed by the next claim; `worker=` on complete/fail/park fences the old worker out. Decisions waiting
for people are `decisions` rows with `status` and `escalate_at` (partial index);
`due_escalations()` lists due ones across desks by id only.

Acceptance (synthetic data against a throwaway PostgreSQL 16, S3's `pg_server` fixture reused through
`tests/conftest.py`; skipped where shared memory is refused): migrations apply, roll back step by step to
an empty database and re-apply; migrated schema equals the models (Alembic comparison plus every CHECK by
name and canonical text); a member of desk A reads and writes nothing of desk B through the app role with
hand-written SQL in every table, with or without `WHERE`; no actor sees nothing; the app role cannot
disable, drop or add policies, switch role, disable triggers or redefine the lookup function, and
`row_security = off` errors instead of leaking; maker, on-behalf-of and instruction givers are refused as
approvers even as superuser; two workers never claim one job (16 threads, 600 jobs, each claimed once);
dedupe holds under 12 concurrent enqueues; parked jobs resume on time and on event; a worker process
killed with SIGKILL holding a job loses it to the next worker once the lease expires. Inside a desk
(`tests/test_db_authz.py`, each attack also run against 0003, where it succeeds): no member closes,
cancels or rewrites a decision or its requirements by SQL, and the guard trigger still refuses if a grant
is widened; change approvals close only with enough valid approvals for the tier (T2 one; T3 two, one a
second approver, typed figure right; single-approver T3 the owner with the figure; a reject wins); no
member moves, re-tiers or inserts a change set; the transition graph and its gates hold for the worker;
pipeline output is read-only for people; staff, rule-review and finding-ruling writes need their roles;
a member without an approver role cannot approve, nor forge `typed_figure_ok` or `single_approver_mode`;
the app enqueues only person-startable kinds and sets no worker column, no urgent priority, no back-dated
or far-future `run_after`, no dedupe key outside `<kind>:<actor>:`; desk owners cannot change
server-controlled desk columns, grant roles by SQL, grant a role to themselves or their groups, or approve
with an approver role outside single-approver mode; removing approvers does not make a decision
single-approver; a removed, demoted or since-promoted-to-owner approver no longer counts at close; people
cannot insert findings.

Not built: `work_items` table (CHANGES.md S1 change 3); row-level visibility of `audit_chain` rows (one
global chain owned by S3; A1 filters events by desk); partitioning or retention of finished jobs. Not
enforceable in the database, left to the services: that an attached folder is one the user may access
(security rule 6, A1/DK1 against Nextcloud; an owner can still insert a `desk_folders` row by SQL);
the evidence behind an autonomy promotion (owner-only, V2); `autonomy_levels.set_by_id` is not tied to
the acting user; the worker role is trusted to assign tiers (it can raise a tier, never lower one)
and may still edit a change set's ops and document while it waits for approval. An approver who approved
through a directory group and has since left that group in the directory still counts (the database sees
the desk's membership rows, not the directory).
Login roles, passwords and TLS are deployment (D1): grant `desk_app` / `desk_worker` to the service's
login roles; never let them own tables, and never grant either to the schema owner. Tests:
`tests/test_db_schema.py`, `tests/test_db_rls.py`, `tests/test_db_authz.py`, `tests/test_queue.py`.

## S4 schema for the one-package edition (`desk/store/models.py`, `migrations/versions/0006_one_package.py`)

Migration `0006_one_package` adds 19 tables and three NOLOGIN roles (no BYPASSRLS; kept on downgrade, like 0001's):

- **`desk_identity`** (identity backend, ID1): the only role with any privilege on `users` (`usr_` ids; `password_hash` must be argon2id), `user_sessions` (only the SHA-256 of the cookie; at most 7 days), `login_attempts` (the per-address limit without process state), `groups` (`grp_`), `group_members` and `identity_links` (provider and external subject to user). Ids cannot be updated and users are never deleted, so approvals and the audit chain keep the `usr_` id.
- **`desk_library`** (built-in library, LB1): the only role on `library_nodes`, `library_versions`, `library_locks` (one holder) and `library_acl` (write and share imply read).
  - Node ids are integers, stored as `nc_file_id`.
  - A node name is one NFC segment: no separator, control or bidi character, and not `.` or `..`.
  - Files carry sha256 (the ETag) and size. Nodes are soft-deleted; live names are unique per folder.
  - Versions are stored by content hash and are write-once except `label`.
- **`desk_ops`** (instance admin): reads and triages `feedback`; reads and prunes `client_errors` and `usage_events`; writes `system_state`; reads job states without `payload` or `dedupe_key`.
- **App and worker roles:** `desk_app` and `desk_worker` have no privilege on identity or library tables.
- **Desk-scoped tables**, with row-level security like S1:
  - `work_items`: members read; workers write their own desk's items; claims are held in the database. A person's request ("Ask the desk") is a plain request only:
    - a role in `desk_person_request_roles()`: owner, member or AI supervisor. Approver roles alone cannot ask, so a reviewer does not also commission work; grant them `member` as well if they should;
    - as themself (`requested_by_id`), queued and unclaimed, with no worker column;
    - a kind in `desk_person_work_item_kinds()` (only `person_request`, contract 1.1.0; every other kind is the pipeline's);
    - priority no higher than the default (`priority >= 5`), so a person cannot jump the queue. Contract `DeskRequest` allows 0-9, so the API must refuse 0-4 or clamp them. A `role` may be named, as `DeskRequest` allows;
    - `refs` checked by `desk_person_work_refs_ok(desk, refs)`: only `WorkRefs` keys (`file_id`, `extraction_id`, `change_set_id`, `finding_id`, `decision_id`, `document_sha256`), string values, each naming an existing object of the same desk.
  - `checkouts`: the checkout id is the one-time download capability.
    - Members read every column but `id` (column grant), so no member can read or probe another employee's unused checkout.
    - Workers create checkouts unused. No role has UPDATE or DELETE on `checkouts`. A checkout is marked used once, only before `expires_at`, and never reset. It lives at most one hour (CHECK `lifetime`; the plan sets no maximum, so this is the schema's own cap).
    - The redemption path (M1's `GET /api/v1/checkouts/{id}/content`) is `checkout_redeem(id, token_sha256)` (SECURITY DEFINER, worker only). It marks the checkout used and returns what to serve only when the presented bearer token's hash is a live token of the checkout's own employee: the database checks that `employee_id` matches and that the employee is not stopped.
    - This function is the only way to mark a checkout used: the worker's direct `UPDATE` has been revoked, because only the function checks the employee and the stop flag.
  - `employee_tokens`: hash only; members never read `token_sha256`; `employee_token_resolve(sha256)` (worker only) maps a live token's hash to desk and employee. A stopped employee's token resolves to nothing, just as it cannot redeem a checkout: the stop flag is a kill switch for the token, so the `stopped` column it returns is always false.
  - `desk_secrets`: encrypted with `DESK_SECRET_KEY`, with `key_id` for rotation; members see names only.
- **Operations tables** (optional desk id, no foreign key):
  - `feedback`: a person files it only as themself and reads only their own. A screenshot is attached by `screenshot_upload_id`, which must name one of the submitter's own `feedback_uploads`. There is no bare content hash, so feedback cannot point at desk evidence or at someone else's upload.
  - `feedback_uploads` (id, sha256, `media_type` png/jpeg/webp as in contract `ScreenshotUpload`, uploader, time): when FB1 receives a `ScreenshotUpload` it stores the bytes, then the app records an upload only as the acting user and reads only that user's uploads; `desk_ops` reads all of them, to show screenshots in the admin's list.
    - Screenshot bytes go to a **feedback namespace kept apart from the desk evidence store**. This differs from FB1's and the contract's (`ScreenshotUpload`, `Feedback.screenshot_sha256`) "stored by hash in the evidence store". The API can still return `screenshot_sha256` by joining the upload row.
    - FB1 must serve a screenshot only through its upload row, from that namespace, and never look a hash up in desk evidence. The database cannot enforce this, because the blob store is outside it.
  - `client_errors` and `usage_events`: the app appends them under the acting user and never reads them back.
  - `system_state`: readable by app and workers; written only by `desk_ops`.
- **Guard triggers:** `desk_caller_kind()` reports members of the three new roles as `app` (most restricted) unless they are also workers. Never grant any of the five roles to the schema owner; give each to its own login role (D1/U1).

Tests: `tests/test_db_s4.py` (67 tests: isolation, sessions, checkouts, tokens, feedback and logs, request, checkout-id, screenshot, expiry, stopped-employee and direct-update attacks (each fails on the unfixed 0006), library constraints, role privileges) and `tests/test_db_schema.py` (apply, roll back to 0005, re-apply; models equal the schema).

Known test-order issue (predates S4): running `test_db_rls.py` before `test_db_authz.py` changes the shared session database and fails 7 authz tests; the default order passes.

## X2 surgical patcher (`desk/xlsx/patcher.py`)

`apply_cell_ops(src, ops, dst, *, file_id=None) -> PatchReport` and `inject_cached_values(path, values)`;
`SurgicalPatcher` implements `desk.interfaces.Patcher`. Input is already resolved to cells (X6).

Built:

- Writes by byte splicing, never by re-serialising: only the touched `<c>`/`<row>` elements and the
  `<dimension>` ref of a sheet change; shared strings are appended (existing entries never renumbered;
  an identical plain entry is reused; inline strings when the package has no shared-strings part);
  table `ref` and `autoFilter ref` grow for appends; `fullCalcOnLoad="1"` is set on `calcPr`.
- Every other zip member is copied as its original raw record (same compressed bytes, local header,
  data descriptor), in the original order, with its central-directory record unchanged but the offset.
  `calcChain.xml` is left byte-identical (no formula is ever removed from an existing cell).
- Appended rows copy the style row's cell styles and row attributes, fill formulas down in relative form
  one per cell (never shared: LibreOffice reads shared formulas with external references as `#REF!`),
  without cached values. Where both the cell above and the table's `calculatedColumnFormula` give a
  formula they must agree. Styled empty cells of the style row are copied as styled empty cells.
- Values: numbers (max 15 significant digits), text (XML and `_xHHHH_` escaping, `xml:space="preserve"`),
  bool, error, empty (style kept), dates as serials (1900 system with the leap-year bug, or 1904) into
  cells whose number format is a date format. Persian/Arabic text is written as UTF-8 untouched.
- In-engine verification before anything is written: each spliced part is re-parsed and compared with
  the original (untouched cells and rows byte-identical, touched cells read back to the planned value,
  shared-string entries unchanged, workbook and table parts equal outside `calcPr`/`ref`), and the output
  archive is re-read to confirm every untouched member record is identical.
- Hardening: zip64, encryption, multi-disk, trailing data, overlapping or duplicate members, unsafe names
  (traversal, absolute, backslash, drive), unknown compression, CRC/size mismatches and oversized parts are
  refused; every XML part is scanned for DOCTYPE/ENTITY before parsing; lxml runs without entities/network.
- Output is deterministic and written atomically (temporary file in the destination folder, then rename).

Refusals (`PatchRefused`, nothing written): formula cells (`formula_cell`), cells inside array or data-table
formula ranges (`formula_cell`), non-anchor merged cells (`merged_non_anchor`), missing or non-worksheet sheets
(`missing_sheet`), locked cells on protected sheets, table header and totals cells, pivot table cells
(`not_input_cell`), appends to protected sheets, to tables with a totals row, not directly below the table,
into a non-empty row, or touching another table without naming it (`op_not_allowed`), unknown table object
(`unknown_table`), a constant under a formula column (`formula_cell`), a formula column not listed, formulas
that disagree with the calculated column, duplicate targets, mixed workbooks, cells with value metadata,
sheets that cannot be located unambiguously (`patch_failed`), dates into non-date cells (`type_mismatch`),
unrepresentable numbers or dates, serial/date disagreement, unpaired surrogates (`unparseable_value`).

Not built: sheet-level `autoFilter` and `_xlnm._FilterDatabase` extension for non-table appends;
conditional-format, data-validation and defined-name ranges are not extended (W8 reports aggregation
coverage); table `sortState` refs are left as they are; zip64 packages are refused, not patched.
Tests: `tests/test_x2_patcher.py`, `tests/test_x2_refusals.py`, `tests/test_x2_libreoffice.py` (marker
`container`; skipped when `soffice` cannot run, e.g. inside the macOS sandbox).

## X3 calculation engines (`desk/xlsx/recalc.py`)

`LibreOfficeRecalculator` and `AsposeRecalculator` implement `desk.interfaces.Recalculator`
(`recalculate(files, main, timeout_s, *, key=None) -> RecalcDetails`, plus `recalculate_many`);
`LibreOfficeTracer` and `AsposeTracer` implement `PrecedentTracer`; `compare(a, b)` gives per-cell
`Disagreement`s with a numeric tolerance (`same_value`, `compare_values`, `cached_formula_values`).

Built:

- Every run works on copies in its own temporary directory with its own throwaway LibreOffice profile
  (or Aspose worker process), in a new process session with a hard deadline; on timeout the whole process
  group is killed (`RecalcTimeout`); crashes and non-zero exits are `RecalcError` with the cause, signal and
  a bounded log tail; the directory is always removed. Inputs pass X1's safety checks first; output size,
  log size, file count, link depth and link-cache size are bounded; several runs can go at once (separate
  profiles, a per-recalculator concurrency cap). On Linux an address-space limit can be set per process.
- The LibreOffice profile: recalculate everything on load; never update links (no external file, DDE or
  `WEBSERVICE` fetch); macro security very high, macro execution disabled, VBA neither loaded nor executable;
  HTTP(S)/FTP through a dead proxy; no OpenCL. Aspose never runs VBA and is licensed from a file
  (`$DESK_ASPOSE_LICENSE`); without one it reports itself unavailable.
- Linked workbooks: neither engine follows a link. A linked workbook given in `files` is recalculated first
  by the same engine and its values are written into the external-link cache of the reading workbook's
  copy (what Excel stores after "update links"); the engine then calculates from that cache. A link whose
  target is not given leaves its readers, and everything depending on them (W3 graph), `uncomputed`.
- Values are read back from the engine's throwaway output with the X1 reader (exact `Decimal` from the
  stored text), with per-cell provenance (`libreoffice`/`aspose`). `uncomputed`: `#NAME?` results (unknown,
  add-in or VBA functions), network or DDE functions, reads of unresolved links, missing results, and their
  dependents. `errors` lists computed error values.
- Precedent tracing (LibreOffice): LibreOffice compiles every formula into a throwaway flat ODF copy; the
  references (shared formulas expanded, structured references resolved by LibreOffice, defined names through
  its own name table, external references) are returned as `'Sheet'!A1:B2` / `'[Book.xlsx]Sheet'!A1`.
  W3 `verify` against it: 0 mismatches on 500 sampled `Purchases.xlsx` cells (INDIRECT cell included),
  300 `Logistics.xlsx` cells (external) and 300 cells each of the Persian and Arabic books.
- `docker/recalc-lo.Dockerfile` (Debian trixie, LibreOffice pinned) and `docker/recalc-aspose.Dockerfile`
  (`aspose-cells-python` pinned, licence mounted at run time), both meant to run with `--network none`.
  Neither image was built here.

First-task findings (LibreOffice 26.2.5.2 on macOS):

- Python-UNO cannot be used on this Mac (LibreOffice's bundled Python is killed at launch), so X3 drives
  LibreOffice through `--convert-to` only; tracing uses LibreOffice's compiled formulas (flat ODF), not the
  UNO `queryPrecedents` call. `--convert-to` never updates external links, whatever the profile says, hence
  the link-cache refresh above. Headless conversion never fires `Auto_Open`/`Workbook_Open`, even with macro
  security at its lowest, so the "macros never run" test can only show the negative.
- Recalculating `Logistics.xlsx` against a changed `Purchases.xlsx` works (an appended PO line moves
  `Summary!C35` and `Dashboard!B2` by the same amount).
- Aspose.Cells is not installed here. Its adapter is built against the documented `aspose-cells-python`
  API (`Workbook`, `LoadOptions`, `CalculationOptions`, `calculate_formula`, `save`, `Cell.get_precedents`,
  `License`) and tested only against a FAKE `aspose.cells` (`tests/fake_aspose`: returns cached values,
  computes nothing). Its real behaviour, precedent tracing and agreement with LibreOffice stay unverified
  until the `aspose` tests run with the licence.

Not built: a warm worker pool (each LibreOffice run starts cold, about 2-3 s per workbook); a UNO back-end
for the container (would allow `queryPrecedents` and in-place link updates); evaluation of `INDIRECT`/
`OFFSET` targets in tracing. Tests: `tests/test_x3_recalc.py` (no engine needed) and
`tests/test_x3_libreoffice.py` (marker `container`; skipped when `soffice` cannot run, e.g. inside the
macOS sandbox); `-m aspose` needs the real library and licence.

## X5 post-apply proof (`desk/xlsx/proof.py`)

`prove(before, after, resolved_ops, *, file_id=None, cached_values=None, report=None) -> Proof` and
`self_test(path) -> PatchSelfTest`; `PostApplyProver` implements `desk.interfaces.Prover`.

Built:

- Independent of X2's own checks: the archives are read with X5's own central-directory walker, parts with
  lxml (no DTD, entities or network), cells with the X1 reader, counts with the X1 fingerprint; the expected
  state of every planned cell is rebuilt from the resolved ops alone (writes, appends with their style row,
  filled-down formulas compared in R1C1 with the style row or the table's calculated column, styled empty
  cells of the style row).
- Archive: same members in the same archive and directory order; every member the ops cannot touch is the
  identical raw record (local header, compressed bytes, data descriptor) with an identical directory record
  but the offset; prefix and end-of-directory identical; the members that may change keep their metadata.
  Members that may change: worksheets named by the ops (or by declared cached values), shared strings, the
  workbook part, the table parts an append extends. `calcChain.xml` must be identical, and every chain entry
  on a touched sheet must still name a formula cell.
- Parts: workbook part equal outside `calcPr`, `fullCalcOnLoad="1"` set whenever ops were applied; shared
  strings append-only (existing `<si>` canonically identical, new entries only plain planned texts, each used
  by a planned cell, `uniqueCount` right); table parts equal outside `ref`/`autoFilter ref`, grown exactly by
  the contiguous appended rows; worksheets equal outside `sheetData` and the dimension ref, the dimension
  grown only to the planned cells, row attributes of untouched rows unchanged, appended rows' attributes from
  the style row.
- Cells: every cell outside the plan canonically identical (and, for identical XML, the same expanded
  formula, so a changed shared-formula master names its whole group); planned cells hold exactly the planned
  value (numbers exact, dates by serial in the 1900 or 1904 system), the planned style index and no formula.
  Violations: `extra_cell`, `missing_cell`, `formula_changed`, `style_changed`, `value_mismatch` with the
  cell; `part_changed` with the part (also for workbook, shared-strings, table and archive problems; no part
  for an unreadable result); `count_changed` for the fingerprint counts (merges, validations, conditional
  formats, tables, charts, pivots, images, comments, hyperlinks equal; cells, formulas and errors differing
  by exactly what the plan adds or removes; workbook-level counts and the sheet list equal). Cells of changed
  worksheets outside the plan are named too. At most 500 violations are listed.
- `cached_values` declares formula cells whose cached values C4 injected after the patch: formula and style
  unchanged, value as declared; an undeclared injection is a violation. `report` cross-checks the patcher's
  report (output hash, changed parts, and `cells_styled` once X2's proposal is accepted).
- `prove` never raises for a bad result file: a proof that cannot finish fails closed with a violation.
- `self_test`: a no-op patch (byte copy, proof with no ops) and a reversible patch (one input cell, a number
  if there is one, changed and written back; both proofs pass; X1 content fingerprint and the cell's value
  and style restored; an empty cell right of the used range is the fallback), all in a temporary directory.

Acceptance (synthetic fixtures; these are code tests, not accuracy on company files): the proof passes on
every X2 result tested (the X2 write sets over all 28 T0/T1 workbooks, 14 append, value and escaping
scenarios, 24 random write sets, no-op patches over all 28); it names an extra cell, a changed formula (own
or shared master), a style index, an untouched part (content, or only a local-header time stamp), a count,
a value mismatch, a missing cell, an edited or unplanned shared string, a wrong table ref, a workbook change,
a calcChain change, report mismatches and undeclared cached values; 200 random single-byte mutations of the
records and directory entries of untouched members (180 over 19 small results, 20 over a `Purchases.xlsx`
append) are all caught; `self_test` passes on all 28 fixtures and fails with a patcher that writes an extra
cell or corrupts the archive.

Not built: the shared-strings `count` attribute is not checked (a hint Excel recomputes); empty cells that
an append drops from a pre-formatted empty row outside the style row's cells are accepted; zip64 results are
refused as unreadable (X2 refuses zip64 too). Tests: `tests/test_x5_proof.py`.

## X4 cell diff (`desk/xlsx/diff.py`)

`diff(before, after, recalc_before=None, recalc_after=None, model=None, *, file_id, graph, limits)` returns
a `CellDiffResult`: the `desk.interfaces.Diff` tuples (`direct`, `ripple`, `format_only`, `added`,
`removed`, `parts_changed`, `lookalikes`; contract `CellDiff` records) plus `changes` (`CellChange`: formula
text before and after, where a moved cell was, which of value/formula/format changed, value origin
cached/engine), `structure` (`StructureChange`), `alignments` (per sheet: key, header rows, rows paired,
moved, added, removed, columns added or removed) and `stats`. `CellDiffer` implements `Differ`.

Built:

- Kinds: `direct` (an input value or a formula text changed; a constant typed over a formula), `ripple`
  (formula unchanged, value moved), `format_only` (style only), `added`/`removed` (rows, columns or sheets
  on one side only). `lookalikes` repeats entries whose `lookalike` is set: Arabic/Persian letters
  (ي/ی, ك/ک, heh forms, tatweel, presentation forms), digit sets (Persian/Arabic/ASCII), invisible
  characters (ZWNJ, zero-width, direction marks, no-break space), digits stored as text against the number
  (N1 `parse_amount`, any digit set and separators), Latin homoglyphs. N3 `lookalike_differences` decides.
- Values exact (`Decimal`, text by code point; a date equals its serial so number/date format switches are
  `format_only`); formula text compared separately, equal when A1 or R1C1 text is equal (rows inserted
  above do not change a formula). Formula values from X3 `RecalcResult`s when given (`uncomputed` not
  compared), else from the file's cache; uncached values are not compared (`stats.values_unknown`); cached
  against engine values use X3 `same_value`.
- Alignment: sheets by name, then content (renames), then position. Columns by header (`match_key`), the
  rest by offset from the nearest matched column. Rows of the sheet's keyed table by primary key (model
  `TableModel`, header row located by its key headers so another version's model fits; else a table object
  or an inferred header with the key inferred from a sample), keys folded with `match_key` so a lookalike or
  digit-set edit of a key keeps its row; duplicates first-come first-served. Rows above the header by
  content (difflib), below the table by offset from its last row. No key: rows by number.
- Streaming: both files are read sheet by sheet, row by row, in lockstep; only out-of-place rows are held,
  spilling past `memory_rows` to a temporary SQLite file (JSON rows). All work bounded by `DiffLimits`
  (`DiffLimitExceeded`, a `DeskError` naming the limit; `file_too_large` until CHANGES.md "X4 change 2").
- Parts: every part whose decompressed bytes differ, explained as macros, external links (target, sheets,
  cache), defined names, styles, sheets (added, removed, renamed, visibility, direction, protection), table
  objects, data validations, conditional formats, workbook protection.
- Optional W3 graph of the after version: each ripple gets `explained` (reached from a changed cell or not).

Acceptance (synthetic data; regression results, not accuracy on company files):

- T1 history v1->v6 (five pairs), with the expected model and with no model (inferred keys): rows added per
  table equal the manifest for all five tables in every pair, nothing removed; status changes summed over the
  pairs equal the manifest's transitions exactly (PO 341 in 11 kinds, shipments 156 in 5); the v5 `Incoterm`
  column is one added column (no shifted cells); Payments rows re-sorted by insertion pair by key (moved,
  never edited); master sheets unchanged.
- X2 pairs: written cells are exactly `direct`, an appended `PO_Lines` row is `added` with its formulas; with
  LibreOffice values the ripple of the S01 append equals the manifest's moved cells (`PO!G307:H307`,
  `Summary!C19,F19,C35,F35,C38`), each explained by the graph.
- Lookalikes in Persian, Arabic and English sheets; a 200,000-row pair (a row inserted near the top, edits, an
  append) in flat memory; a full re-sort spilling to disk.

Not built: aligning two keyed tables side by side on one sheet (the largest keyed table drives the rows);
recognising a formula that changed only because columns were inserted between its references (reported
`direct` with both texts); chart and pivot-cache contents (reported as part changes); which change set
wrote a cell (`overwrote_change_set_id`, H1). Tests: `tests/test_x4_diff.py`, `tests/test_x4_t1.py`
(LibreOffice parts marked `container`), `tests/test_x4_memory.py`.

## W8 impact analysis (`desk/model/impact.py`)

`ChangeImpactAnalyzer(engines).analyze(ops, base_files, models, desk_id, change_set_id) -> ImpactReport`
(the `ImpactAnalyzer` protocol); `analyze_detailed(...)` returns `ImpactAnalysis` with the report plus the
resolved ops, hygiene results, engines that ran or could not, values moved outside the graph and step
timings. Composes X6 (resolve, hygiene), X2 (patch), X3 (recalculate, compare), X4 (diff), W3 (graph) and
W2 (rules); nothing of theirs is reimplemented.

Built:

- Resolve every changed workbook (refusals raise `ImpactRefused` with the resolver's issues; a base file
  whose hash is not its model's version is `base_version_mismatch`), patch copies under the workbooks' own
  names in a private temporary directory (always removed), run hygiene on each patched copy.
- Recalculate the base set and the patched set (changed plus linked workbooks from `base_files`) with every
  configured engine, before and after in parallel; the base result is cached per engine and file hashes.
  An engine that cannot run is recorded (`recalc_failed`, `params.cause = "unavailable"`, and
  `ImpactAnalysis.engines_unavailable`), never replaced by cached values; `engines` lists only engines
  that ran. No engine at all raises `ImpactError`.
- Dependents from the W3 graph of the patched set, across workbooks, plus the formulas filled into appended
  rows; each with before and after per engine, `moved`, `engines_agree`, table, column and row key, grouped
  by workbook and sheet (moved first). X4 ripples the graph does not reach are listed too.
- Every rule of every workbook checked before and after (`models=`, `previous=`) and split with W2
  `compare`; confirmed rules newly violated block, inferred rules at 99% support or more warn.
- Formula integrity: no formula replaced; uniformity (an appended row carries every formula of its style
  row, a write keeps its column's formula); aggregation coverage (any formula in any workbook of the set
  whose range starts at or above the table's first data row and stops before the first appended row);
  references to emptied cells and new `#REF!`; new error values in every formula cell of every workbook,
  every engine.
- Unresolved items of the models and the graph the change can reach (reach meets a changed or dependent
  cell, the item's cell is a dependent, or a dependent reached only through a dynamic edge); engine
  disagreements (X3 `compare`); cells no engine computed.
- Bounded by `ImpactLimits` (ops, files, cells written and read, dependent cells, listed cells, issues,
  coverage checks) and a time budget (`ImpactLimitExceeded`, `file_too_large` with `params.limit` until
  CHANGES.md "W8 change 1"). Deterministic: the id hashes the inputs, every list is sorted, the clock is
  injectable.

Acceptance (synthetic data; regression results, not accuracy on company files):

- All nine T1 scenarios with reports (S01-S08, S10) equal the manifest in summary, direct cells and row
  keys, dependents per workbook and sheet with counts, moved cells and formulas, rule split and violation
  counts, all five integrity checks with their issue addresses and ranges, unresolved items with
  `reached_from`, reasons and `blocking`, both with a scripted engine (`tests/test_w8_impact.py`) and with
  real LibreOffice (`tests/test_w8_libreoffice.py`, marker `container`, values equal the generator's within
  X3's tolerance). Differences that come from W2 and the T1 fixture, applied explicitly in
  `tests/w8_util.py`: S03 `rul_r25` not reported (W2 change 4), S07 `rul_r57` reported (W2 change 3), S02
  `rul_r10`/`rul_r23` effect `none` below the 99% threshold (W2 change 6), `rul_u09` checked with X1's
  R1C1 (T1 defect), date cells written into date columns read back as dates with their serial (T1 writes
  the serial as a number).
- S09, S11, S12 raise `ImpactRefused` with `calculated_column`, `unknown_key`, `duplicate_key`.
- 50-row append to `PO_Lines` of the 1,200-row workbook with Logistics: 8.7 s on this Mac, one LibreOffice
  engine (limit 30 s).
- Second engine unavailable recorded; two engines disagreeing (a stale engine) send exactly the moved cells
  to `engine_disagreements`; a failing engine run is a warning; new error values and failed hygiene block;
  a faulty fill-down breaks uniformity; emptied inputs and `#REF!` are references to empty areas; listing
  limits truncate with full counts; limits and the time budget raise and leave no temporary files.

Not built: Aspose values here (no library or licence; the two-engine path is tested with a second
scripted engine); `support_before` of status-transition rules (W8 has no version before the base, so W2
gives 0/0); exactly which written cell reaches an unresolved item found through the graph (all written
cells are listed).
## P1 PDF ingest, text-layer gate, rendering (`desk/pdf/ingest.py`, `textlayer.py`, `render.py`)

`ingest(path | bytes, *, password=None, limits=PdfLimits()) -> PdfDoc`; `page_text(doc, n) -> list[Word]`
(`page_words` gives `PdfWord`s with page-point boxes, line texts and character statistics);
`gate(doc, n) -> GateResult` (`gate_report` gives every finding and metric); `render(doc, n, dpi=300) -> PNG
bytes`; `detect_script(page_text | doc, n)` (N3's `detect_script` on the words). Pages are 1-based everywhere.
Needs the `pdf` extra (pypdfium2, numpy).

**Library: PDFium (pypdfium2) for parsing, words and rendering.** Chosen by running both candidates on the T0
invoices. pdfplumber/pdfminer.six returned Persian and Arabic as reversed presentation forms (`ﺵﻭﺮﻓ` for
`فروش`), `(cid:N)` for unmapped glyphs, and has no text render mode or "no Unicode mapping" signal; it is pure
Python (slower, a second parser). PDFium is Chrome's continuously fuzzed parser, folds presentation forms to
letters, flags glyphs without a usable ToUnicode entry (`FPDFText_HasUnicodeMapError`), gives per-glyph boxes,
render mode and angle, and renders with the same parser and coordinates. Its weakness for Persian: its own bidi
pass re-orders the character list and mirrors some brackets and not others. So order is not taken from PDFium:
words are rebuilt from glyph geometry with a compact UAX #9 (rules W2, W4, W5, W7, N1/N2, L2 run on the visual
sequence, per column segment), and bracket orientation is set by position in the word.

**Coordinates (for `PageRegion` and citations).** Page points: PDF points on the page *as displayed* (CropBox,
after /Rotate), origin top-left, y down (`PdfWord.box_pt`, `PageInfo.width_pt/height_pt`). Normalised: the
same divided by the displayed width and height (`Word.box`, the contract `Box`). A PNG from `render` at `dpi`
shows exactly the displayed page, so pixels = points x dpi / 72. `user_to_display` / `display_to_user` convert
from and to PDF user space. Word boxes are PDFium's loose glyph boxes (advance width by ascent and descent).

**Safety.** By default every PDFium call runs in a fresh worker (`python -I -m desk.pdf.ingest --worker`) with
CPU, address-space (Linux), file-size 0, core 0 and descriptor limits, a minimal environment, a wall-clock
timeout and a cap on the size of its answer; answers are JSON plus PNG bytes, never pickle; crashes, signals and
floods become typed errors. Pre-scan and limits: file bytes, trailer `/Size` and `obj` headers, pages, page side,
objects and characters per page, render pixels (checked before allocating), visibility renderings per page. Forms are never initialised (no
JavaScript, no XFA), nothing is fetched, actions are never followed, attachments never extracted; JavaScript,
OpenAction, Launch, URI, GoToR, SubmitForm, embedded files, XFA, AcroForm and RichMedia are recorded in
`PdfDoc.active_content` and refused with `refuse_active_content=True`. Encrypted files are refused unless a
password is given (owner-password-only files say `opens_with_empty_password=True`; pass `password=""`). Errors:
`PdfMalformed`, `PdfEncrypted`, `PdfLimitExceeded`, `PdfTimeout` (`DeskError`s; `params.pdf_error`, `limit`,
`actual`, `maximum`). Memory: the worker's `RLIMIT_AS` is enforced on Linux (production); macOS ignores it, so
there only the pixel and size limits and the timeout bound a run. `isolate=False` runs the same operations
in-process (tests; no timeout possible there).

**Gate reasons** (`GATE_REASONS`; blocking unless noted): `no_text_layer`, `unmapped_glyphs`,
`control_characters`, `private_use_characters`, `legacy_encoding_mojibake` (Latin-1 letters, or UTF-8 read as
Latin-1), `reversed_rtl_order` (Persian/Arabic words that are known words only reversed, or start with teh
marbuta), `digits_reversed` (dates and grouped amounts valid only reversed), `missing_spaces` (implausibly long
words), `invisible_text` (over 5% of characters in render mode 3/7: an OCR layer of unknown quality),
`hidden_text` (the prompt-injection pattern: any word that adds no pixels, at any share of the page),
`visibility_unverified` (words the visibility test could not settle within its budget: fail closed),
`low_text_coverage` (glyph-like ink not covered by word boxes, after removing text objects and long rules);
notes: `presentation_forms_folded`, `zwnj_missing_suspected`, `rotated_text`. `GateResult.reasons` holds the
blocking codes when not trusted, else the notes.

**The gate is defence in depth, not the trust boundary.** Each round of review found another way to draw text
that a person does not see; the gate closes the ones known, but text-layer words are never trusted on the gate
alone for model input. `GateResult.basis` and `PdfDoc.text_trust` say so (`"text_layer_gated"`). P3 must
cross-check every text-layer word against an independent reading of the rendered page (a vision reader or OCR,
P2) and drop words the rendered page does not show: what a person sees is what the model reads.

**Hidden text.** Visibility is decided per character: switching off the text object that draws a character
(`FPDFPageObj_SetIsActive`) must change some pixel inside that character's own box (1 px of slack for grid
fitting) by at least 48 grey levels, counting only pixels outside every sibling character drawn by the same
objects (a neighbour kerned under it cannot vouch for it; a character left no pixel of its own fails closed as
`visibility_unverified`), and a word is shown only if every character passes. Below 100 DPI (pixel limit), a
unit with a doubtful character is tested once more alone at 100 DPI in a window within the pixel limit, since
grid fitting may draw a thin glyph a pixel into its neighbour. A silent object inside
a word (a white, transparent, clipped or 0.1 pt tail on a visible stem), the clipped part of one object, or
white letters that only erase part of a neighbour are hidden. White, near-white, transparent, clipped and covered
text (under a later shape or image) is caught wherever it sits, also over busy backgrounds. A fake-bold
character's dropped copy masks its glyph, so the copy's object is switched off with it for that character's box
only; every other character the copy's object contributes is tested with that object alone (a copy cannot carry
hidden letters). Every unit (the objects switched off together) is tested alone: one window rendering with
everything on and one with only that unit off, over a window covering its own characters. Nothing else is
switched off, so a change inside a unit's boxes can only come from that unit, and no object's declared bounds
matter (earlier rounds batched units by their bounds; a font that under-declares its bounds could then vouch for
a hidden word, so batching was removed). The baseline is the same window, not the full page: a window rendering
can place a glyph a pixel away from the full page's. Cost: about 40 us per rendering of one glyph object; the T0
and P1 pages need 4 to 756 renderings and gate in 7 to 50 ms as before, a 500-object page 1020 (112 ms), a
3000-object page 6020 (0.26 s). Budgets: `PdfLimits.max_visibility_renders` (20,000 per page) and all windows
together at most 50 pages of pixels; words left
over are `visibility_unverified` (fail closed). An invisible word (render mode 3/7) counts as an OCR layer only
over a visible scan of text: image objects alone (paths, shadings and text switched off, rendered on a
transparent bitmap) must cover its whole box, ink in glyph-sized 8-connected shapes must be at least 15% of the
box core (all ink at most 60%), spanning half the box width in at most 2 x characters + 2 column runs; and, with
every object drawn except the invisible words' own (so later shapes, images, forms and visible text count), and
in the page as rendered, at least 80% of those glyph pixels must still be ink and that rendering must not be a
fill. Dot screens, specks, flat or light fills, vector textures, half-covered words and scans covered by a later
white or dark shape, image, form or text (glyphs or a wide stroke) fail; anything else is
hidden text, whatever its share. Off-page words and words under 1.5 pt are hidden outright.

`page_words`/`page_text` run the same visibility test and drop hidden and unverified words (lines are rebuilt
from the kept words; `PageText.hidden_stripped` counts them), so a caller that skips the gate still never
passes invisible text to a model. The gate itself assesses the unstripped extraction. Both render at 100 DPI,
lowered to fit `max_render_pixels` (not below 36 DPI, else `PdfLimitExceeded`); `GateReport.metrics` has
`gate_dpi`, `hidden_words`, `unverified_words`, `invisible_unbacked_words` and `visibility_renders`.

**Rendering.** RGB on white, annotations drawn, forms not; PNG with IHDR, pHYs, one IDAT (filter 0, zlib 6),
IEND only; byte-identical across runs, processes and isolated or in-process mode for one PDFium build
(`pdfium_version()` names it; pdfium 159.0.8149.0 with pypdfium2 5.15.2 here).

**Fixtures.** T0's six PDFs plus P1's own, built by `tests/pdf_fixtures/generate.py` (a `uv` script; synthetic
and labelled; byte-identical on rerun except the two encrypted files): visual-order Persian with an intact
ToUnicode (must be trusted and read logically), private-use and Latin-1 ToUnicode maps, reversed ActualText
(letters and digits), words without spaces, a scan under an invisible OCR layer, white, tiny and off-page text,
half text and half image of text, pages rotated 90/180/270 with a CropBox, three pages, two encrypted files,
active content. `manifest.json` records expected verdicts, reasons and word boxes.

Acceptance (synthetic data; regression results, not accuracy on company files):

- Gate: the T0 broken layer is refused (`unmapped_glyphs`, `control_characters`, `legacy_encoding_mojibake`);
  the clean English, Persian and Arabic invoices and the bank statement pass; the image-only scan is refused
  (`no_text_layer`, `low_text_coverage`); every P1 fixture gets its expected verdict and reasons.
- Words: all 61 + 59 + 53 + 79 T0 words found with boxes within 1.4 pt of the manifest (the broken layer's 59
  boxes too, with wrong texts); P1's visual-order page and the rotated, cropped pages match their manifests;
  independently, PDFium's own rendering has ink inside every word box and none outside them.
- Rendering at 300 DPI is byte-identical (two workers, in-process, a separate interpreter).

T0 findings: its generator draws digit tokens left to right without the bidi rules (`۱۴۰۴-۰۸۷` after Persian
letters is displayed `۰۸۷-۱۴۰۴` by any UAX #9 renderer, `۱۰٪` as `٪۱۰`), and draws `100)` in the Arabic
invoice as an opening bracket; the tests compare those tokens order- and bracket-insensitively. Its manifest
keeps a ZWNJ in `شش‌گوش` that is not in the text layer.

Not built: reading order across columns (lines are read across the page; segments of one line are ordered by
the line's direction); in a left-to-right line a number just left of right-to-left words is read as preceding
them (the visual order cannot tell); vertical and rotated text runs are kept in content order (`rotated_text`);
glyphs PDFium cannot map are reported, not repaired; a qpdf structural check; per-document caching (P3 caches
by hash); reading the scan under an OCR layer: the evidence check proves text-like ink of the right extent is
there, not that it says what the words say, so a texture of glyph-sized dark shapes under invisible words still
counts (the synthetic scan fixture passes the 15% threshold with margin up to 20%, so it cannot be raised much
without real scans to tune on). Tests: `tests/test_p1_ingest.py`, `tests/test_p1_textlayer.py`,
`tests/test_p1_render.py`, `tests/test_p1_hidden.py`, `tests/test_p1_hidden_review2.py`,
`tests/test_p1_hidden_review3.py`, `tests/test_p1_hidden_review4.py` and `tests/test_p1_hidden_review5.py` (the
five security reviews' cases, on hand-written synthetic PDFs).

## W4 structure discovery (`desk/model/discover.py`, `discover_layout.py`, `discover_columns.py`)

`discover_structure(source, structure)` returns the workbook's tables as `TableModel`s. `discover()` also returns candidate and foreign keys (with orphans and N3 lookalikes), formula regions per column (W3), cross-sheet and cross-workbook references (W1), unresolved items, and per-finding confidence and evidence. It is pure code over the X1 `CellSource` and `WorkbookStructure`, and its output is deterministic.

- **Layout.** Excel table objects are taken as declared, clamped to the sheet's filled extent. Other blocks are split by empty rows and columns, and a header (up to 3 rows: merged, group or bilingual, including right-to-left Persian and Arabic sheets) is found under any title block. Totals rows come from aggregate formulas or a total label.
- **Columns.** Types use N1-N3: serial or text dates (calendar from N2 or the workbook's own serial dates), amounts with currency, identifiers, statuses from validation lists or formula comparisons, mixed digit sets. Roles (input, calculated, mixed) come from R1C1 patterns.
- **Limits.** `DiscoveryLimits` bounds cells read per sheet and workbook, merged area, blocks, table size and table count. Past a bound the sheet, block or table is left out and covered by an unresolved item plus a `not_discovered` finding naming the limit (fail closed). Hostile merges, block counts and table objects finish in well under a second.

Acceptance: the three T1 variants equal `expected/model_{en,fa,ar}.json` apart from documented fixture differences (the generator's internal English ids; its whole-column R1C1 bug in three formulas), about 0.7 s per workbook. Tests: `tests/test_w4_t1.py`, `tests/test_w4_synthetic.py`, `tests/test_w4_limits.py`.

## W7 model store and model diff (`desk/model/store.py`, `desk/model/modeldiff.py`)

`PgModelStore(engine, desk_id, *, person=None, audit=None)` implements `ModelStore` over S1's `workbook_models`, `model_versions` and `model_rules`. The default service path runs as `desk_worker`; `person=(sub, groups)` runs on `desk_app` acting as that person.

- **Save.** `save` diffs the candidate against the current version. A `rows_only` change writes nothing and returns the current id. Otherwise it inserts a new immutable version (next number, `previous_id`, status `draft`), moves the current pointer, and sets the workbook to `awaiting_confirmation` (first version) or `drift_hold` with a hold per affected table.
- **Reviews.** Reviews arriving with discovery output are cleared: discovery can never carry a person's confirmation. Reviews of unchanged items carry over; reviews of changed items are dropped with a note on the item (`save_detailed` lists both). `review(...)` covers tables, columns, keys, links and rules on the current version, by a person holding the owner role; the person path reviews rules only, without a note (S1 column grants). `accept(mv, by)` confirms the version, activates the workbook and clears holds.
- **Reading.** `get(file_id, at_version)` takes a model version id, a file version id (the model in force then) or nothing (current); older versions read as `superseded`.
- **Audit.** Every state change appends an S3 event in the same transaction; an audit failure rolls the change back.
- **Diff.** `diff_models(a, b)` matches items by identity and compares definitions only. A table's own range is compared by top-left cell and columns (its extent is its data). Every other row bound (formula area references, region ranges, region reads, unresolved location and reach, link-end ranges) follows the row rule: the start row is compared as written (relative R1C1 rows resolved with a region's first row; a column's per-row formula keeps them relative), and the end row is ignored only when, in both versions, it lies in the same related table at the same offset from that table's last data row (the table grew or shrank). The related table is the single table on the referenced sheet holding the reference's columns and start row (a column region's or link end's own `table_id` only if that table holds them); none, several or another workbook means the row is compared as written. Positions (non-column region ranges, single cells read or located) may move with their table only from a totals row or below its last data row in both versions (a totals cell under a growing table); inside the data rows they are compared as written. So `SUM(H2:H300)` to `SUM(H10:H300)`, or to `SUM(H2:H250)` while the table still ends at 300, is `structural`; a total over the whole column growing with the data, including the fixture's `Shipments!K1` (one row short of the table in every version, offset -1), stays `rows_only`. `classify` gives `rows_only`, `additive` (only additions) or `structural` (anything moved, removed or changed).

Acceptance: the T1 history diffs equal `model_diffs.json` (v4→v5 `structural`, the others `rows_only`); confirmations survive unchanged items; row security holds between desks and roles; rows dropped from a total, a read range or a link end are `structural`. Tests: `tests/test_w7_modeldiff.py`, `tests/test_w7_modeldiff_rows.py`, `tests/test_w7_store.py`.

Not built yet: reviews of unresolved items (no review field in the contract); notes on the person path; a database-enforced immutability trigger and an item-review table (proposed migration 0007); support updates on rows-only saves.

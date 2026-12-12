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

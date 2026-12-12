# Contract changes

The contracts are frozen after P00 (PLAN.md section 1). A package that needs a change proposes it
here and stops work on the affected part until the coordinator accepts it.

## How to propose

Add an entry at the top of "Proposed" with:

- **Package and date.**
- **Change.** The exact shape change (field, type, enum value, route, tool), in `desk/types.py` terms.
- **Kind.** `additive` (new optional field, new enum value, new route, new named type: minor version)
  or `breaking` (removed or renamed field, narrowed type, new required field: major version).
- **Why.** What cannot be built without it.
- **Who is affected.** Packages that read or write the shape.

## How an accepted change is made

1. Edit `office/desk/desk/types.py` (or `desk/contractgen/openapi.py`, `desk/contractgen/mcp.py`) and
   bump `CONTRACT_VERSION`.
2. `cd office/desk && uv run python -m desk.contractgen` and `cd server && npm run gen:types`.
3. Add or update a valid and an invalid example under `examples/` for the changed type.
4. `uv run pytest -q` in `office/desk` and `npm run -s typecheck && npm test && npx vitest run -c vitest.web.config.ts` in `server`.
5. Move the entry to "Accepted" with the new version number.

Adding a Python dependency is not a contract change.

## Proposed

None pending: every proposal left by the merged packages was ruled in 1.1.0 (see Accepted).

## Accepted

### 1.1.0 - P01 (one-package edition), 12 December 2026

Additive (minor version): no existing field, route or type changed meaning; existing enums only gained values;
descriptions that named Keycloak or Nextcloud now name the backend-neutral concept. Generated files, OpenAPI
(75 operations, 32 new) and the MCP tool list (15 tools, none gained a write) regenerated.

**New for the one-package edition (PLAN.md R4.4 P01, R4.5).**

- Identifiers: `usr_` (`UserId`, a person's internal subject id, never changed; external identities are linked
  to it), `grp_` (`GroupId`), `fbk_` (`FeedbackId`), and `ses_` (`SessionId`, the public handle of a sign-in
  session, needed to list and revoke sessions; never the secret). "People are Keycloak subject ids" is now
  "people are internal subject ids" (`Principal`, `Actor`, `PrincipalRef`). `DeskFolder.nc_file_id` and
  `LibraryStat.nc_file_id` are documented as the library's node id for any backend.
- Routes: sign-in (`login`, `logout`, `changePassword`, `listSessions`, `revokeSession`, `searchDirectory`;
  `getMe` gains `username`, `groups`, `is_admin`, `password_change_required`); admin (`listUsers`, `createUser`,
  `updateUser`, `listGroups`, `createGroup`, `setGroupMembers`, `getAdminHealth`, `getBusy`, `setMaintenance`,
  `listClientErrors`, `listUsage`, `listFeedback`, `updateFeedback`, `exportFeedback`); feedback
  (`createFeedback`, `reportClientError`); library (`uploadFile` with optional `If-Match` and 412,
  `createFolder`, `getFileContent`, `listFileVersions`); viewer (`listSheets`, `getCells`: sheet by index,
  range by `RangeRef` pattern, at most 5,000 cells); AI staff (`provisionTeam`, `createRequest`,
  `listWorkItems`); activity (`verifyAudit`). `listShadowComparisons`, `getExtraction`, `getCitation`,
  `getCitationCrop`, `getPageImage`, `getDeskMetrics` (and the MCP tools `get_extraction`, `desk_metrics`)
  document a 501 with reason `not_in_this_edition`.
- Security scheme `office_session` (cookie `__Host-office_session`) beside `oidc`. Passwords are request-only
  (`Password`, `NewPassword`: `writeOnly`, hidden from `repr`); no response type has a password, hash, token,
  cookie or secret property (`test_no_response_carries_a_password_or_session_secret`). The session secret is
  only in the cookie; `LoginResult` carries `Me` and `AuthSession`.
- Types (schema files `identity`, `feedback`, `viewer` are new): `LoginRequest`, `LoginResult`, `AuthSession`,
  `PasswordChange`, `User`, `UserCreate`, `UserUpdate`, `ExternalIdentity`, `Group`, `GroupCreate`,
  `GroupMembersUpdate`; `Feedback`, `FeedbackCreate`, `FeedbackContext`, `ScreenshotUpload`, `FeedbackUpdate`,
  `FeedbackExport`, `ClientErrorReport`, `ClientErrorRecord`, `UsageRecord`, `AdminHealth`, `DeadJob`,
  `DiskUsage`, `BusyStatus`, `MaintenanceRequest`; `LibraryUploadResult`, `FolderCreateRequest`; `SheetList`,
  `ViewerSheet`, `ViewerCell`, `CellStyle`, `CellOverlay`, `CellWindow`; `TeamProvisionRequest`, `TeamStatus`,
  `DeskRequest`; `AuditVerification`; pages `UserPage`, `GroupPage`, `DirectoryPage`, `AuthSessionPage`,
  `FeedbackPage`, `ClientErrorPage`, `UsagePage`, `FileVersionPage`, `WorkItemPage`. `WorkItem` gains
  `request` and `requested_by` (the asking person, barred from approving); `WorkItemKind` gains
  `person_request`.
- Events: `feedback.created` {feedback_id, kind, screen}, `system.updated` {from_version, to_version,
  alembic_head, rolled_back}, `system.migrated` {from_edition, to_edition, files, versions}; `SubjectRef.kind`
  gains `feedback` and `system`.
- Reason codes: `not_in_this_edition`, `authentication_failed`, `password_policy`, `range_too_large`,
  `maintenance_mode`.
- `desk/interfaces.py`: `Identity` (`authenticate`, `session_create`, `session_resolve`, `session_revoke`,
  `sessions`, `get`, `search`) and `IdentityAdmin` (local backend only: users, groups, own password, external
  links); `Session {sub, groups, display_name, locale, is_admin, session_id, expires_at}`, `NewSession`
  (cookie hidden from `repr`); errors `AuthenticationFailed`, `TooManyAttempts`, `PasswordRejected`,
  `NotInThisEdition`.

**Rulings on the proposals left by the merged packages.** "Accepted" means the shape is in 1.1.0; owners switch
their interim constants (`_LIMIT_CODE`, `_INTERIM_CODE`, `_BROKEN_CODE`, `_INTEGRITY_CODE`,
`desk.pdf.ingest.CODE_*`, `HIDDEN_SHEET_RULE` ...) in their own packages; P01 did not edit implementation
modules.

| Proposal | Ruling | Reason |
|---|---|---|
| S1 change 1 (`Queue.heartbeat`, `signal`, `worker=`, `permanent=`) | Accepted | Leases and parked jobs are needed by `desk-worker` and `desk-recalc`; `PgQueue` already has them |
| S1 change 2 (`Job.priority` 0-9, lower first) | Accepted | Documented on `Queue.enqueue` |
| S1 change 3 (`work_items` table) | Accepted | S4 owns the table (R4.4); `WorkItem.requested_by`, `request`, kind `person_request` and the work-item routes added |
| S1 change 4 (`acting_as` from the authenticated caller) | Amended, accepted | Values are the `Identity` session's `sub` (`usr_`) and `groups` (`grp_`), not Keycloak ids; documented on `Session` |
| W8 change 1 (`impact_limit_exceeded`) | Accepted | Required by R4.4 |
| W8 changes 2, 3 (what `analyze` raises; engines that cannot run) | Accepted | Documented on `ImpactAnalyzer.analyze`, using `engine_unavailable` (X3 change 3) |
| W8 change 4 (`files_affected` wording) | Accepted | Description now matches what W8 and T1 count; documentation correction |
| W8 change 5 (`IntegrityResult.count`) | Accepted | Optional field, default 0; the review screen needs the true count |
| W8 change 6 (`IntegrityIssue.detail` keys) | Accepted | Recorded here as the template catalogue R0/FW translate |
| W8 notes for T1 | Noted | Fixture matters, no contract change |
| P1 change 1 (`pdf_*` reason codes) | Accepted | Additive codes; P1 switches `CODE_*` when the PDF side track resumes |
| P1 change 2 (move PDF errors, `PdfDoc`, `PageInfo` to interfaces) | Rejected for 1.1.0 | P1 is parked; moving classes means editing `desk.pdf.ingest`. Re-propose with P2 |
| P1 change 3 (1-based pages, box conventions) | Accepted | Documentation |
| P1 change 4 (`GateResult.basis`) | Accepted, already merged | In `interfaces.py` since the fourth P1 review; P3's hard requirement stands |
| P1 change 5 (0004/0005 authority in the database) | Accepted | Documentation; "Keycloak subject id" reads "internal subject id" |
| X6 change 1 (`Reason.table_id`, `row_key`) | Accepted | Optional fields; the resolver and review screen name the row |
| X6 change 2 (`no_new_hidden_sheets`, `new_hidden_sheet`) | Accepted | Additive enum values |
| X6 change 3 (resolver documentation) | Accepted | No dedicated `limit_exceeded` code; `op_not_allowed` with `params.limit` stays |
| X6 change 4 (`only_cell_write_parts_changed`) | Accepted | Additive enum value for the positive allowlist |
| X5 change 1 (`Prover.prove` keywords) | Accepted | Matches `PostApplyProver` |
| X5 change 2 (`cells_styled` cross-check) | Accepted | Follows X2 changes 2 and 3 |
| X5 change 3 (`reversible_patch` wording) | Accepted | Byte identity is unachievable; description now says what X5 checks (documentation correction) |
| X5 convention (`part_changed`, `count_changed`) | Noted | No shape change |
| X4 change 1 (`CellDiff` formula, `before_address`, `changed`) | Accepted | LB2 and the review screen need formula edits and moved rows |
| X4 change 2 (`diff_limit_exceeded`) | Accepted | Additive code |
| X4 change 3 (`homoglyph`) | Accepted | Additive value |
| X4 change 4 (`Diff.structure`, `StructureChange` in the contract) | Rejected for 1.1.0 | Not needed before LB2; moving X4's type means editing `desk.xlsx.diff`. Re-propose with LB2 |
| X3 change 1 (Aspose values convention) | Accepted | Documentation |
| X3 change 2 (`Recalculator.recalculate(key=)`) | Accepted | Matches `LibreOfficeRecalculator` |
| X3 change 3 (`recalc_timeout`, `engine_unavailable`) | Accepted | Additive codes |
| X3 change 4 (`PrecedentTracer` reference form) | Accepted | Documented on `trace` |
| W3 change 1 (`graph_limit_exceeded`) | Accepted | Additive code |
| W3 change 2 (`circular_reference`, `DependencySummary.cycles`) | Accepted | Additive value and optional field |
| W3 change 3 (`to_summary(file_id)`, `verify_book`) | Accepted | Matches `FormulaDependencyGraph`; W9-lite needs linked workbooks |
| W2 change 1 (pinned grammar) | Accepted | `RULE_GRAMMAR` replaced by W2's grammar (a superset); W6a writes to it |
| W2 change 2 (`check`/`check_all` keywords) | Accepted | Matches `RuleEngine` |
| W2 change 3 (`ReferentialRule.where`) | Accepted | W6a's referential miner and T1 `rul_r57` need it |
| W2 change 4 (`UnitConsistencyRule.selector_lookup`) | Rejected for 1.1.0 | `unit_consistency` is deferred (R4.8); re-propose with the W6 history kinds |
| W2 change 5 (`SequenceRule.pattern` doc) | Accepted | Description updated |
| W2 change 6 (warn threshold vs T1) | Contract stands | 99% stays; the T1 fixture changes (`rul_r10`, `rul_r23`) |
| W2 change 7 (`invalid_rule`) | Accepted | Additive code |
| W1 (`Ref.spill`, `approximate`, `unresolved`; `ParsedFormula.dynamic_kinds`, `error_code`) | Accepted | Optional dataclass fields; `ParsedFormulaDetail` keeps comparing as before |
| S3 change 1 (`audit_chain_broken`) | Accepted | Additive code; `AuditVerification.reason` uses it |
| S3 change 2 (`prev_hash` as ASCII hex; real test vector) | Accepted | `AuditEntry.first.json` hash regenerated with S3's code (`fe17716b...`); the checkpoint signature stays a placeholder (needs the signing key) |
| S3 change 3 (checkpoint message) | Accepted | Documentation |
| S2 (`evidence_integrity_failed`) | Accepted | Additive code |
| X1 (`CellRecord.array_ref`, `formula_kind`; `content_sha256`; `ExternalWorkbook.sheet_names`; `unsafe_file`) | Amended, accepted | `formula_kind` also allows `shared_unparsed`, which X1 emits; W7 needs the content hash |
| L1 (eight model reason codes) | Accepted | Additive codes |
| X2 changes 1-3 (six codes, `apply_cell_ops(file_id=)`, `cells_styled`) | Accepted | Additive; matches `SurgicalPatcher` |

**Proposals as submitted** (kept for the record; all ruled above):

#### S1 database schema and work queue, 12 December 2026 (not blocking)

- **Change 1.** `interfaces.Queue` gains what `PgQueue` already provides: `heartbeat(job_id, worker,
  lease_s=300.0) -> bool`; `signal(event, desk) -> int` (resume jobs parked on `event`); keyword
  `worker: str | None = None` on `complete`, `fail` and `park` (refuses with `LeaseLost` when the job was
  reclaimed by another worker after its lease expired, so a job is never finished twice); keyword
  `permanent: bool = False` on `fail`. **Kind.** additive (new Protocol methods and optional keywords).
  **Why.** "A killed worker's job is reclaimed" needs a lease that a live worker can extend and a fence
  against the old worker finishing late; "park until event" needs a way to raise the event. Until
  accepted they are extras on `PgQueue`; `PgQueue` passes `isinstance(q, Queue)` either way.
  **Who.** S1 (implements); every worker loop (C1, C4, NC2, P3, W9, B1).
- **Change 2 (clarification).** `Job.priority`: lower runs first, 0-9, like `WorkItem.priority`; the
  database refuses other values. `interfaces.Queue.enqueue` documents only the default 5. **Kind.**
  documentation.
- **Change 3 (question for the coordinator).** `WorkItem` (`itm_`) has no table in S1's list, but
  `next_items`/`complete_item` (M1, B1) and security rule 8 ("an instruction reference is accepted only
  for a work item the proposing employee has claimed") need one, with the claim held in the database. S1
  can add `work_items` (same tenancy and queue mechanics) in a follow-up revision, or B1 can own it.
  Nothing in S1 is blocked. **Who.** B1, M1, C1.
- **Change 4 (clarification, no shape change).** How the database learns who is acting: A1 (and any
  service acting for a person) sets the Keycloak subject id and group paths of the authenticated caller per
  transaction with `desk.store.models.acting_as` / `set_actor`; row-level security keys on them. Workers
  scope a transaction to the job's desk with `as_service`. This is the database half of security rule 5:
  the values come from the verified token or the stored record, never from bot input. **Kind.**
  documentation. **Who.** A1, M1, DK1, every package writing desk data.
#### W8 impact analysis, 12 December 2026 (not blocking)

W8 is built on the frozen shapes; nothing in `types.py` or `interfaces.py` was edited. `desk/model/impact.py`
returns a plain `ImpactReport`; `analyze_detailed` returns `ImpactAnalysis` (a dataclass around the report)
with what the contract has no place for.

- **Change 1.** Add `ReasonCode.impact_limit_exceeded` ("an impact analysis went past one of its bounds or
  its time budget"). **Kind.** additive. **Why.** `ImpactLimitExceeded` must carry a `Reason`; until accepted
  it uses `file_too_large` with `params.limit` naming the bound (`max_ops`, `max_files`, `max_direct_cells`,
  `max_cells_read`, `max_dependent_cells`, `max_unresolved`, `max_coverage_cells`, `time_budget_s`) and
  `params.component = "w8_impact"` (one constant, `_LIMIT_CODE`, as in X4 and W3). **Who.** W8, C1, C4, A1, R0.
- **Change 2 (documentation of `ImpactAnalyzer.analyze`).** It raises instead of returning a report when
  there is nothing to report: `ImpactRefused` (a `DeskError` with `issues: tuple[Reason, ...]`, the X6
  `OpIssue`s, an X2 `PatchRefused` reason, `base_version_mismatch` when a base file's hash is not its model's
  `file.sha256`, `unknown_file`, `workbook_not_onboarded` for a base file without a model, `op_not_allowed`
  for a change set with only file operations), `ImpactLimitExceeded`, and `ImpactError` (`recalc_failed` with
  `params.cause = "no_engine"` when no engine ran, `"rule_error"` when a model rule cannot be evaluated).
  `models` must hold a model for every file in `base_files` (linked workbooks included); the copies are
  recalculated under `model.file.name` so external links resolve by file name. **Who.** W8, C1, C4.
- **Change 3 (documentation, follows X3 changes 1 and 3).** An engine that cannot run is a warning in
  `reasons`: `recalc_failed` with `params.engine` and `params.cause = "unavailable"` (a run that failed:
  `"failed"`); it becomes `engine_unavailable` when X3 change 3 is accepted. `ImpactReport.engines` lists
  only engines that ran; with one engine `DependentCell.values` has one entry and `engines_agree` is true.
- **Change 4 (documentation).** `ImpactSummary.files_affected` counts workbooks with a written cell or a
  dependent formula (what T1 counts: in S03 `Logistics.xlsx` holds a dependent that does not move), not only
  workbooks whose values moved. `dependent_cells` and `DependentGroup` also include formula cells whose value
  moved although the graph does not reach them (X4 ripples: volatile functions, stale links), so the reviewer
  sees every moved value; `ImpactAnalysis.moved_outside_graph` names them. `moved_cells` never counts written
  cells. Proposed wording for `files_affected`: "Workbooks with a written cell or a dependent formula".
- **Change 5 (optional).** `IntegrityResult.count: int = 0` (issues found; `issues` is bounded by
  `ImpactLimits.max_integrity_issues`). **Kind.** additive. Until accepted the reason for a failed check
  carries `params.issues` (found) and `params.listed`. **Who.** W8, R2.
- **Change 6 (documentation: message templates R0/R2 translate).** `IntegrityIssue.detail` keys:
  `integrity.formula_replaced` {formula}, `integrity.not_filled_down` {column, expected, actual},
  `integrity.column_formula_broken` {expected, actual}, `integrity.aggregation_misses_row` {range,
  appended_row, formula} (T1's key), `integrity.reference_to_empty` {cell}, `integrity.reference_removed`
  {engine}, `integrity.new_error` {error, engine}. Blocking: a newly violated confirmed rule, a new error
  value, a replaced formula, a failed hygiene rule (code per rule: `protection_changed`, `new_external_link`,
  `new_macro`, `new_volatile_function`, `data_leaking_function`, `defined_names_changed`). Warnings only:
  `unconfirmed_rule_warning`, `uniformity_broken`, `aggregation_not_covering`, `reference_to_empty`,
  `unresolved_reached`, `engine_disagreement`, `uncomputed_cell`, `linked_file_missing`, `recalc_failed`.
- **Notes for the T1 fixture owner (no contract change).** The expected reports' `direct[].after` of date
  columns is the serial as a number (`{"type": "number", "value": "45991"}`); X1 reads the written cell back
  as `{"type": "date", "value": "2025-11-30", "serial": "45991"}` because the column is date-formatted. The
  rule differences of S02 (`warns` below 99%), S03 (`rul_r25`) and S07 (`rul_r57`) are W2 changes 3, 4 and 6;
  `rul_u09` is the R1C1 defect W2 and W3 describe. `support_before` of `rul_r85` is the model's 341/341 in
  T1; W8 has no version before the base, so W2 gives 0/0 (and `support_after` counts every row present in
  both versions, 307/308, where T1 writes 0/1).
#### P1 PDF ingest, text-layer gate, rendering, 12 December 2026 (not blocking)

P1 is built on the frozen shapes; nothing in `types.py` was edited. `interfaces.py` gained one optional field
(Change 4), at the coordinator's direction in the fourth security review.

- **Change 1.** `ReasonCode` gains `pdf_malformed`, `pdf_encrypted`, `pdf_limit_exceeded` and `pdf_timeout`.
  **Kind.** additive (new enum values). **Why.** Typed PDF refusals need codes the app can translate; today
  they reuse `unsupported_media_type` (malformed, encrypted) and `file_too_large` (limits, timeout) with
  `params.pdf_error` naming the kind (`desk.pdf.ingest.CODE_*`, one place to switch). **Who.** P1 (writes),
  P3, NC2, A1, R-screens (read).
- **Change 2.** The error classes `PdfError`, `PdfMalformed`, `PdfEncrypted`, `PdfLimitExceeded`,
  `PdfTimeout` (now in `desk.pdf.ingest`, subclasses of `DeskError`) and the value types `PdfDoc`, `PageInfo`
  move to `desk.interfaces`. **Kind.** additive. **Why.** P2 and P3 catch them and pass `PdfDoc` around;
  `interfaces.py` names `GateResult` and `Word` but no document type. **Who.** P1, P2, P3.
- **Change 3 (documentation, no shape change).** `page_text(doc, n)`, `gate(doc, n)`, `render(doc, n, dpi)`
  take 1-based page numbers (as `Citation.page`). `Word.box` is the contract `Box` (normalised, top-left of
  the displayed page, after /Rotate and CropBox); page points with the same origin are in `PdfWord.box_pt`
  and pixels are points x dpi / 72 in `render`'s PNG, which is what `PageRegion` needs. `GateResult.reasons`
  are codes from `desk.pdf.textlayer.GATE_REASONS`: the blocking codes when `trust` is false, informational
  notes (`presentation_forms_folded`, `zwnj_missing_suspected`, `rotated_text`) when it is true.
  `detect_script(page)` takes a `PageText` or `(doc, n)`. `render` returns PNG bytes. **Who.** P2, P3, R0.
- **Change 5 (clarification, no shape change).** Migration `0004_authz` puts decision, change-set, approval
  and job authority in the database. A person's actions go through: `decision_approve(id, verdict,
  typed_figure, cell_verdicts, comment)` (computes `Approval.typed_figure_ok`; approver role `approver` or
  `second_approver`, or `owner` in single-approver mode), `decision_close_approval(id)` (closes a change
  approval from its valid approvals and moves the set to `approved`), `decision_resolve(id, option_id,
  value, note)` (other kinds; roles per kind: model confirmation and drift owner; finding ruling, disputed
  reading, filing ambiguity owner/approver/second approver; question and shadow disagreement any role),
  `decision_cancel(id, note)` (owner). Change set state moves only through `change_set_transition(id, to)`
  (worker) along the `ChangeSetState` graph plus `waiting_approval -> validating` (partial approval re-
  validates) and `validating -> approved` for T0. The app may start only the jobs of
  `desk_person_job_kinds()` (`workbook.onboard`, `change_set.revert`, `decision.acted`, `folder.index`),
  with dedupe keys `<kind>:<acting user>:...` and `run_after` at most one day ahead. Roles are added only
  by `desk_grant_role(...)` (owner, never to themself or their own groups). People open no findings by SQL:
  `Finding.source` has no person value, so findings stay pipeline and AI-employee output; workers re-check authority from the database, never from the payload.
  **Kind.** documentation. **Who.** A1, C1, C3, C4, V2, W9, NC2.
  Migration `0005_approval_gate`: `waiting_approval -> validating` only after a `partial` change
  approval; a change set's tier never drops below the highest it has had (`tier_floor`, database only,
  not in the contract); a set ever above T0 or ever sent for approval never takes the T0 shortcut.
- **Change 4.** `GateResult` gains `basis: Literal["text_layer_gated"] = "text_layer_gated"`, and `PdfDoc`
  (P1's own type) gains `text_trust: str = "text_layer_gated"` (`desk.pdf.ingest.TEXT_LAYER_GATED`). **Kind.**
  additive (new optional field with a default). **Why.** The gate is defence in depth, not the trust boundary:
  four security reviews each found another way to draw text a person does not see. A text layer that passes
  the gate is "gated", never "seen". **Hard requirement for P3:** cross-check every text-layer word against an
  independent reading of the rendered page (a P2 vision reader or OCR) and drop words the rendered page does
  not show, whatever `GateResult.trust` says: what a person sees is what the model reads. **Who.** P1
  (writes), P3 (must enforce), C2, M1 (read).

#### X6 operation resolver and hygiene rules, 12 December 2026 (not blocking)

- **Change 1.** `Reason` gains `table_id: Slug | None = None` and `row_key: RowKey | None = None`.
  **Kind.** additive (new optional fields). **Why.** The resolver must name op index, table, key and
  column in every issue; `Reason` has `op_index` and `column_id` but no table or key. Until accepted
  X6 writes them as `params.table_id` (as the T1 refused scenarios already do) and `params.row_key`
  (the key as written, `col=value; col=value`). **Who.** X6 (writes), C1, W8, R2, M1 (read).
- **Change 2.** `HygieneResult.rule` gains `"no_new_hidden_sheets"`, and `ReasonCode` gains
  `new_hidden_sheet`. **Kind.** additive (new enum values). **Why.** The hygiene rules must refuse a
  sheet that is new and hidden or whose visibility changed; there is no rule value for it. Until
  accepted X6 reports it as a failing `protection_unchanged` result whose `detail` names the sheet
  (`desk.xlsx.hygiene.HIDDEN_SHEET_RULE`, one constant to switch). **Who.** X6, C1, R2.
- **Change 3 (documentation, no shape change).** `resolve(ops, model, source)` returns `OpResolution`
  (PLAN's `list[ResolvedOp] | list[OpIssue]`), takes the `Op` list of a whole change set and resolves
  only the cell operations of `model.file.file_id`; file operations and other workbooks are skipped
  and op indexes stay the change-set index, so C1 calls it once per workbook. A `WriteCellOp` from
  `set_cell` carries no `table_id`; set_cell inside a table is refused (`op_not_allowed`, or
  `calculated_column` / `not_input_cell`), so bots always address table rows by key. Limits that are
  exceeded are reported as `op_not_allowed` with `params.limit` naming the limit; a dedicated
  `limit_exceeded` reason code would read better. **Who.** C1, W8, C4.
- **Change 4.** `HygieneResult.rule` gains `"only_cell_write_parts_changed"`. **Kind.** additive (new
  enum value). **Why.** Security review: hygiene now has a positive allowlist. Every new, changed or
  removed part must be one the X2 patcher can change: worksheet cells, rows and dimension; shared
  strings; `calcPr` in the workbook part; the range of extended tables. Until this is accepted, X6
  reports violations under the closest existing rule:
  - connection, query-table, external-link and `.rels` parts under `no_new_external_links`, with the
    changed connection, command, URL and DDE targets;
  - embeddings, OLE, ActiveX, binary and any other part under `no_new_macros`;
  - worksheet content outside `sheetData` (conditional formats, x14 extensions, validations,
    hyperlinks) and table definitions under `no_data_leaking_functions`.

  New or changed data-validation formulas are classified like cell formulas. **Who.** X6, C1, R2.

#### X5 post-apply proof, 12 December 2026 (not blocking)

X5 is built on the frozen shapes; nothing in `types.py` or `interfaces.py` was edited.

- **Change 1.** `Prover.prove(before, after, resolved_ops, *, file_id: FileId | None = None,
  cached_values: Mapping[tuple[str, str], CellValue | None] | None = None, report: PatchReport | None = None)`.
  **Kind.** additive (keywords with defaults). **Why.** `ProofViolation.file_id` is required but an empty op
  list (the no-op self test) names no workbook, as for X2 change 2. C4 proves after
  `inject_cached_values`, which changes the cached values of formula cells (appended formulas and existing
  dependents): undeclared, that is a violation (a formula cell changed beyond the plan); declared, X5 proves
  the formula and style unchanged and the value as declared. `report` lets the proof cross-check the
  patcher's output hash, `parts_changed` and `cells_styled`. `desk.xlsx.proof.prove` and `PostApplyProver`
  already take them. **Who.** X5, C4, W9.
- **Change 2 (honours X2 changes 2 and 3).** `self_test` calls `apply_cell_ops(src, [], dst, file_id=...)`.
  When `PatchReport.cells_styled` exists, `prove(..., report=...)` compares it with X5's own set (the style
  row's cells inside the table's columns that are neither inputs nor formulas): a cell reported but not
  derived is `extra_cell`, one derived but not reported `missing_cell`. Without it X5 derives the set from
  the op, so nothing waits for the acceptance. **Who.** X2, X5.
- **Change 3 (documentation).** `EngineSelfTest.reversible_patch` says "A patch and its reverse restore
  identical bytes". Not achievable byte for byte with a surgical patcher: `calcPr fullCalcOnLoad="1"` stays,
  a shared string appended by a text round trip stays, and a rewritten cell can lose a redundant `t="n"`.
  Proposed text: "A patch and its reverse both pass the proof and restore the original content (X1 content
  fingerprint, the cell's value and style)", which is what X5 checks. **Who.** X5, W9, R4 (display).
- **Convention (no shape change).** Problems outside cells are `part_changed` with `part` set (workbook
  part beyond `calcPr`, shared strings edited or renumbered, table ref, archive order, local headers); an
  unreadable result is `part_changed` with `part` absent; `count_changed` puts `"<sheet> <field>=<n>"` in
  `expected`. A changed shared-formula master is reported on every cell whose expanded formula changed.

#### X4 cell diff, 12 December 2026 (not blocking)

X4 is built on the frozen shapes; nothing in `types.py` or `interfaces.py` was edited. `desk/xlsx/diff.py`
returns `CellDiffResult`, a subclass of the `Diff` dataclass, carrying what the contract has no place for.

- **Change 1.** `CellDiff`: add `formula_before: str | None = None`, `formula_after: str | None = None`
  (A1 text as stored, leading `=`), `before_address: CellAddress | None = None` (where the cell was when its
  row or column moved; absent for `added`) and `changed: list[Literal["value", "formula", "format"]] = []`.
  **Kind.** additive. **Why.** The plan asks for formula text compared separately from the value; today a
  formula edit with an unchanged value reaches H1, V1-V3 and the review screen as a `direct` entry whose
  `before` equals its `after`, with nothing saying what changed, and a moved row's old address is lost.
  `CellChange` already carries all four (`formula_before/after`, `before_sheet/before_ref`,
  `value_changed/formula_changed/format_changed`). **Who.** X4 (writes), H1, W8, V1, V2, R2.
- **Change 2.** Add `ReasonCode.diff_limit_exceeded` ("a cell diff went past one of its bounds").
  **Kind.** additive. **Why.** `DiffLimitExceeded` must carry a `Reason`; until accepted it uses
  `file_too_large` with `params.limit` naming the bound (`max_cells`, `max_differences`,
  `max_pending_rows`, `max_sheets`, `max_graph_seeds`) and `params.component = "x4_diff"`. One constant
  (`_LIMIT_CODE`) switches it. **Who.** X4, H1, W8, A1, R0.
- **Change 3.** `LookalikeNote.kind`: add `"homoglyph"` (Latin text with a Cyrillic or Greek letter that
  renders alike, e.g. `АCME` with a Cyrillic А). **Kind.** additive. **Why.** N3 `lookalike_differences`
  reports it; none of the four kinds fits, so X4 files it under `arabic_persian_letters` with
  `detail` starting `homoglyph:`. **Who.** X4, N3, R0.
- **Change 4 (optional).** `Diff` (interfaces.py): add `structure: tuple[StructureChange, ...] = ()` and
  move `StructureChange(kind, target, before, after)` into the contract, with `kind` an enum
  (`macros_added/removed/changed`, `macro_sheets_changed`, `external_link_added/removed/target_changed/
  sheets_changed/cache_changed`, `defined_name_added/removed/changed`, `styles_changed`,
  `sheet_added/removed/renamed/visibility_changed/direction_changed/protection_changed`,
  `workbook_protection_changed`, `table_added/removed/range_changed/columns_changed/formulas_changed`,
  `data_validation_added/removed`, `conditional_format_added/removed`, `part_added/removed`).
  **Kind.** additive. **Why.** `parts_changed` names parts; H1 and the hygiene rules (X6 `new_macro`,
  `new_external_link`, `protection_changed`) need to know what the part change means. **Who.** X4, X6, H1, R2.
- **Semantics settled by X4 (documentation, no shape change).** `added`/`removed` are cells of rows,
  columns or sheets that exist on one side only (an X2 `append_row` gives `added` cells; W8 counts them
  with `direct` as the change set's cells); a value typed into an empty cell of an existing row is `direct`.
  `lookalikes` repeats entries of the other lists whose `lookalike` is set (it is a view, not a sixth kind).
  `row_key` uses the model's key column ids; without a model the key columns are named `col_<letter>`.
- **Note for the T1 fixture owner (no contract change).** In `expected/model_*.json`
  `ColumnModel.header_cells` holds cell references (`["A1"]`) instead of header text; X4 uses `header`.

#### X3 calculation engines, 12 December 2026 (not blocking)

- **Change 1 (settles the open T1 gap "no Aspose values"; convention, no shape change).** Aspose values
  are carried exactly like LibreOffice values: one `EngineValue` with `source="aspose"` next to the
  `source="libreoffice"` one in `DependentCell.values` and `EngineDisagreement.values`, and
  `ImpactReport.engines["aspose"] = "Aspose.Cells <version>"`. Both engines' values are read back by
  the X1 reader from the engine's own throwaway saved copy, so they have the same `CellValue` shapes and
  numbers are exact decimals of the stored text (Aspose's doubles as Aspose writes them). An engine that
  could not compute a cell gives `before`/`after` `None` for its source (the cell is in
  `RecalcResult.uncomputed`). When Aspose is not available the report has no `aspose` entries and no
  `engines["aspose"]`; `engines_agree` then means "no disagreement among the engines that ran", and a
  reader must look at `engines` to know whether a second engine checked the value. The T1 reports
  (LibreOffice only) are therefore valid as they are; Aspose values are added when T1 is regenerated on
  a machine with the licence. Disagreement means `desk.xlsx.recalc.same_value` fails: numbers and dates
  (by serial) within `|a-b| <= max(1e-9, 1e-9 * max(|a|,|b|))` by default, text exactly, empty equals
  empty text. **Who.** X3 (writes), W8, X4, C1, R4 (read).
- **Change 2.** `Recalculator.recalculate(files, main, timeout_s=120.0, *, key: str | None = None)`:
  the workbook key used in the result's `CellKey`s (W8 passes the file id; default the file name).
  **Kind.** additive (keyword with a default). X3 also offers `recalculate_many(files, mains, ...)`
  (a linked workbook recalculated once for several mains) and returns `RecalcDetails`, a `RecalcResult`
  subclass with `provenance`, `linked`, `unresolved_links`, `duration_s`. **Who.** X3, W8, W9.
- **Change 3.** New `ReasonCode` values `recalc_timeout` and `engine_unavailable`. **Kind.** additive.
  **Why.** Until accepted X3 raises `RecalcTimeout` and `EngineUnavailable` with `recalc_failed` and
  `params.cause` (`timeout`, `not_installed`, `unavailable`, `start`; also `crashed`, `exit`,
  `no_output`, `output_too_large`, `duplicate_name`, ...). **Who.** X3, W8, W9 (self-test), R0.
- **Change 4 (documentation of `PrecedentTracer`).** References are sheet-qualified Excel-style text:
  `'Sheet'!A1:B2`, whole columns `'Sheet'!J:J`, external `'[Book.xlsx]Sheet'!A1` (file name only);
  defined names and structured references resolved; direct, static precedents only (`INDIRECT` and
  `OFFSET` targets are not evaluated). W3 `verify` already accepts this form. **Who.** X3, W3.

#### W3 formula dependency graph, 12 December 2026 (not blocking)

- **Change 1.** Add `ReasonCode.graph_limit_exceeded` ("a dependency-graph build or query went past
  one of its bounds"). **Kind.** additive. **Why.** `GraphLimitExceeded` must carry a `Reason`; until
  accepted `desk/model/graph.py` uses `file_too_large` with `params.limit` naming the bound
  (`max_formula_cells`, `max_query_steps` ...). One constant (`_LIMIT_CODE`) switches it.
  **Who.** W3, W8, W9, A1 (surfacing), R0 (translation).
- **Change 2.** Add `"circular_reference"` to `UnresolvedItem.kind`, and `cycles: int = 0` (circular
  reference groups found) to `DependencySummary`. **Kind.** additive. **Why.** W3 detects cycles; today
  they are listed as `kind="other"` with `detail` starting `circular_reference:` and the summary has no
  place for them. **Who.** W3 (writer), W8, W9, R4 (readers).
- **Change 3.** In `desk/interfaces.py` `DependencyGraph`: `to_summary(self, file_id: str | None = None)`
  (a graph spans a workbook and its linked workbooks; the summary is per workbook, default the first)
  and `verify_book(self, file_id, tracer, sample)` (the `sample` of `verify` names no workbook; `verify`
  keeps meaning "the first workbook"). Document on `Region`: in `dependents`/`precedents` results
  `unresolved=True` means "reached only through a dynamic, bounded-reach or over-approximated edge:
  may be affected", and `depth` counts region steps. **Kind.** additive (new optional parameter, new
  method). **Why.** W8 and W9 need the linked workbook's summary and verification. W3 implements both
  already; nothing is blocked. **Who.** W3, W8, W9.
- **Notes for the T1 fixture owner (no contract change).** In `expected/model_*.json` the
  `formula_r1c1` of regions that read whole columns is malformed (`Invoices!$J:$J` written as
  `Invoices!R[8]C[-3]`; X1 and W3 give `Invoices!C10`); `input_ranges` is `0` (not computed); XLOOKUP
  appears in `functions` as `".XLOOKUP"`. W3's acceptance test compares everything else exactly and
  names these three exceptions.

#### W2 rule language and evaluator, 12 December 2026 (not blocking)

W2 is built on the frozen shapes; nothing in `types.py` or `interfaces.py` was edited. Items 1 and 2
document what `desk/model/rules.py` already does; items 3-5 are needed to express two T1 rules exactly.

- **Change 1: pin the rule expression grammar** (the T1 gap: "the contract leaves the grammar open").
  Replace `RULE_GRAMMAR` (shown in the `Rule` description of `rule.schema.json`) with the grammar in the
  `desk/model/rules.py` module docstring. Differences from the current text, all supersets of it:
  - `==` is an alias of `=` and `<>` of `!=`; strings may be quoted with `'` or `"` (T1 writes
    `status == 'Delivered'`); no escapes, no control characters, at most 256 characters.
  - Comparisons take any expression on both sides; comparisons do not chain (`a < b < c` is rejected).
    `in` / `not in` lists hold 1-64 literals (strings, numbers, `-` numbers, `true`, `false`).
  - `row_arithmetic.expression` and `running_balance.expression` may be written as an equation with the
    target on one side (`total == net + vat`, T1's form) or as the right-hand side alone
    (`qty * unit_price`, the P00 example); both mean the same rule.
  - `round(x)` / `round(x, n)` with an integer literal n in -15..15, half away from zero (Excel);
    `min`/`max`/`coalesce` take 2-16 arguments.
  - Identifiers: column ids of the rule's table, then ASCII defined names of the home workbook whose
    `refers_to` is a number or one cell, matched case-insensitively (T1 `rul_r11` uses `vatrate`).
    `and or not in true false` are reserved.
  - Limits: 500 characters (as now), 200 tokens, nesting depth 32, 256 tree nodes; evaluation work
    (rows x nodes) bounded per rule. Exact decimal arithmetic, 34 digits.
  - Value semantics: numeric comparisons at 15 significant digits (Excel precision) before the
    tolerance; empty is 0 in arithmetic and "" against text; error values propagate through
    arithmetic and make comparisons false; a checked value that is an error is a violation.
  **Kind.** documentation (description text of `Rule`; regenerate the schemas). **Who.** W2 (implements),
  W6 (writes expressions), R0 `RuleSentence`, R4.
- **Change 2.** `RuleEvaluator.check` / `check_all`: keyword-only `models: Mapping[str, WorkbookModel] |
  None = None` (models of linked workbooks, for cross-workbook `referential`, `cross_equality`,
  `check_cell`, `total_coverage`), `previous: Mapping[str, CellSource] | None = None` and
  `previous_model: WorkbookModel | None = None` (the prior version, for `status_transition`; without it
  no transition is tested and the rule holds with support 0/0). **Kind.** additive (keywords with
  defaults). **Why.** One `model` cannot locate a table in another workbook, and a transition needs two
  versions. `RuleEngine` already takes them. **Who.** W2, W8, H1, W9.
- **Change 3.** `ReferentialRule.where: Condition | None = None` (row filter). **Kind.** additive.
  **Why.** T1 `rul_r57` (Payments.Reference -> Invoices.Inv_No) is meant for `Type = "INV"` rows only;
  without a filter W2 tests all 585 rows (support 585/585 instead of 289/289) and scenario S07's
  appended payment (whose reference is not an invoice number) is reported as a new violation.
  **Who.** W2, W6, R4.
- **Change 4.** `UnitConsistencyRule.selector_lookup: LinkEnd | None = None` and
  `selector_lookup_key: Slug | None = None`: the expected currency of a row is the value of
  `selector_lookup` (e.g. `suppliers.currency`) in the row whose key equals this row's
  `selector_lookup_key` (e.g. `po_lines.supplier`), compared with `selector_column`. **Kind.** additive.
  **Why.** T1 R25/R26 mean "line currency == the supplier's currency"; the frozen shape cannot say
  where that currency lives, so W2 checks only that the selector is a currency and that written units
  agree with it. Scenario S03's expected `rul_r25` violation is therefore not reported. **Who.** W2, W6.
- **Change 5 (clarification).** `SequenceRule.pattern`: the contract shows a template (`PO-{n}`), T1 writes
  a regular expression (`^PO-2025-\d{4}$`). W2 accepts both: a text with one `{n}` is a template; anything
  else is a restricted regular expression (literals, `.`, `\d \w \s`, escaped punctuation, simple
  classes, `? * + {m} {m,n}` up to 64, `^ $`; no groups, alternation, backreferences or lookaround),
  matched in linear time without backtracking; the sequence number is the last run of digits. Proposed:
  say so in the field description. **Kind.** documentation.
- **Change 6 (decision needed).** `RuleOutcome.effect` says an unconfirmed rule warns at >= 99% support.
  T1's impact reports mark `rul_r10` (283/289) and `rul_r23` (29/30) as `warns` in S02. W2 follows the
  contract (`RuleEngine(warn_support=0.99)`, configurable). Either the fixture or the threshold changes.
- **Change 7 (optional).** `ReasonCode.invalid_rule` so a rule rejected at load (`RuleLoadError`, codes
  `unexpected_token`, `unknown_identifier`, `type_error`, `too_deep`, `bad_pattern` ...) can be surfaced
  as a `Reason` by W6/W7/R4. **Kind.** additive.

T1 fixture issues found (for the T1 owner, not contract changes): the expected `formula_r1c1` of
`rul_u09` (all three variants) converts the whole-column references `Invoices!$J:$J` / `$A:$A` as
`R[8]C[-3]` / `R[-1]C[-3]`; X1 gives `Invoices!C10` / `Invoices!C1`, and with that text the column is
uniform (585/585). The manifest's status-transition support (341, 156) counts something other than
rows present in two consecutive versions (W2 tests 1,033 and 937 over the six versions, none violated).

#### W1, 12 December 2026: reference details on `Ref` and `ParsedFormula` (not blocking)

- **Change.** In `desk/interfaces.py` (no wire schema changes):
  - `Ref`: add `spill: bool = False` (an `A1#` / `ANCHORARRAY` spill anchor, size unknown),
    `approximate: bool = False` (a bounding-box over-approximation, e.g. `A1:INDEX(A:A,n)`) and
    `unresolved: str | None = None` (why the reference could not be resolved: `unknown_name`,
    `unknown_table`, `unknown_column`, `no_this_row`, `unknown_sheet`, `external_name`,
    `circular_name` ... full list in `desk/model/formula.py` `RefDetail`).
  - `ParsedFormula`: add `dynamic_kinds: tuple[str, ...] = ()` (values of `UnresolvedItem.kind`
    plus `unbounded_reference`) and `error_code: str | None = None`.
  - Document two conventions W1 already follows: `range is None` implies unresolved (not the
    reverse: an unknown sheet keeps its range), and `dynamic` is True whenever `error` is set.
- **Kind.** additive (new optional fields with defaults).
- **Why.** W3 and W8 must tell an unresolved or spill reference from an ordinary one. W1 carries
  these today on `ParsedFormulaDetail` (a `ParsedFormula` subclass that compares equal to the plain
  value), so nothing is blocked; the proposal makes them part of the frozen seam instead of a
  W1-specific extra.
- **Who is affected.** W3, W5, W8, W9 (readers); W1 (writer).

#### S3 audit chain, 12 December 2026

- **Change 1.** Add `ReasonCode.audit_chain_broken` ("the audit chain or a checkpoint failed
  verification"). **Kind.** additive. **Why.** `AuditChainBroken` must carry a `Reason`; until accepted,
  `desk/store/audit.py` uses `insufficient_evidence` with `params.check` (`chain`, `signature`,
  `empty`) and `params.seq`. One constant (`_BROKEN_CODE`) switches it. **Who.** S3, A1, I9 alerts, R0.
- **Change 2 (clarification, no shape change).** README decision 9 should say that `prev_hash` enters
  the digest as its 64 lowercase hex characters in ASCII, i.e.
  `sha256(prev_hash.encode("ascii") + canonical_json_bytes)`. This is what S3 implements and what the
  PostgreSQL trigger recomputes (`sha256(convert_to(prev_hash || event_json, 'UTF8'))`).
  The `hash` in `examples/event/valid/AuditEntry.first.json` (`41d6bc...`) matches none of hex, raw
  bytes or no prefix for that event (hex gives `fe17716b...`); like the `signature` in
  `Checkpoint.signed.json` it is a placeholder. Proposed: regenerate both examples from S3's code so
  they are real test vectors. **Kind.** documentation and examples. **Who.** S3, A1 (export), E1.
- **Change 3 (clarification).** The checkpoint signature covers `f"{seq}:{root_hash}:{at}"` with `at`
  as serialised in the checkpoint's JSON (pydantic `mode="json"`); S3 truncates `at` to whole seconds
  in UTC (`...Z`). The evidence-store object is the checkpoint's canonical JSON without
  `evidence_sha256`. **Kind.** documentation.

#### S2 evidence store, 12 December 2026

- **Change.** Add `ReasonCode.evidence_integrity_failed` ("stored or supplied evidence bytes do not
  match their sha256, or a write-once object would be replaced").
- **Kind.** additive (new enum value).
- **Why.** `EvidenceIntegrityError` is a `DeskError` and must carry a `Reason`; no existing code says
  "integrity". Until accepted, `desk/store/evidence.py` uses `insufficient_evidence` with
  `params.check` naming the failed check (`forged_hash`, `content_mismatch`, `overwrite_refused`,
  `invalid_hash`, ...) and `file_too_large` for the size limit. Switching is one constant
  (`_INTEGRITY_CODE`). Nothing else is blocked.
- **Who is affected.** S2; readers of evidence (C1, C4, P3, V1) that surface the reason; R0 for the
  translation.

#### X1 - 12 December 2026: reader facts the frozen shapes cannot carry

All additive. X1 works without them today: the extra facts travel in X1's own types
(`desk.xlsx.reader.ReadCell`, a `CellRecord` subclass; `WorkbookDetails`; `ExternalLinkDetails`;
`desk.xlsx.fingerprint.ContentFingerprint`) and nothing in `types.py` or `interfaces.py` was edited.

- **Change.**
  1. `interfaces.CellRecord`: add `array_ref: str | None = None` (the array formula range a cell
     belongs to; the anchor carries the formula) and `formula_kind: Literal["normal", "shared",
     "array", "data_table"] | None = None`.
  2. `types.Fingerprint`: add `content_sha256: Sha256 | None = None`; `types.SheetCounts`: add
     `content_sha256: Sha256 | None = None`. A hash of cell content (type, exact value, formula
     with shared formulas expanded), merges, validations, conditional formats, tables, hyperlink
     and comment positions; unchanged by zip order, timestamps, document properties, styles-only
     edits or shared/inline string re-serialisation. `parts` cannot answer "did the content
     change", because any re-save rewrites every part.
  3. `types.ExternalWorkbook`: add `sheet_names: list[SheetName] = []` (W3/W5 need them to map
     `[1]Sheet!A1` to a linked workbook's sheets before the file is resolved).
  4. `types.ReasonCode`: add `unsafe_file` for files refused for safety (XML DTD or entities, zip
     bomb, size and count limits). X1 now uses `unsupported_media_type` with `params.unsafe=true`
     and `params.cause` (`xml_dtd`, `zip_bomb`, `part_size`, ...).
- **Kind.** additive (new optional fields with defaults, new enum value).
- **Why.** Array membership and the content hash are needed by X4 (diff), X5 (proof), W3 (graph)
  and W7 (row-only versions create no new model version); a typed refusal code lets the app say
  "refused for safety" instead of "unsupported file".
- **Who is affected.** X1 (fills them), X4, X5, W3, W5, W7, C1 (reads), R0/R4 (displays the code).

#### L1 reason codes for model calls - L1, 12 December 2026

- **Change.** Add to `ReasonCode` in `desk/types.py`: `url_not_allowed`, `model_output_invalid`,
  `model_unavailable`, `model_context_exceeded`, `model_auth_failed`, `model_error`, `ladder_exhausted`,
  `checker_same_family`.
- **Kind.** `additive` (new enum values).
- **Why.** `UrlNotAllowed`, `ModelOutputInvalid` and `NeedsPerson` (in `desk/interfaces.py`) must carry a
  `Reason`, and no existing code describes a refused gateway URL, an invalid model output, an unavailable
  model, a full context window, an exhausted escalation ladder or a checker of the maker's family. L1
  is not blocked: until accepted it sends the nearest existing code (`op_not_allowed`,
  `unparseable_value`, `insufficient_evidence`) and the exact code in `Reason.params["l1_code"]`; the
  mapping is one table (`_INTERIM_CODE` in `desk/llm/client.py`), emptied when this is accepted.
- **Who is affected.** L1 (writes); C1, C2, P2, P3, V1 and the Desk app (read and translate reason
  codes); R0's translation catalogue gains eight entries.

#### X2 surgical patcher, 12 December 2026

- **Change 1.** New `ReasonCode` values `locked_cell`, `array_formula_range`, `table_structure_cell`,
  `pivot_table_cell`, `ambiguous_op` and `unsafe_package`.
  **Kind.** additive. **Why.** X2 refuses these cases today with the closest existing code
  (`not_input_cell`, `formula_cell`, `patch_failed`) and an English message; the Desk app cannot translate
  the precise reason. Nothing is blocked: X2 keeps the current mapping until accepted.
  **Who is affected.** X2 (raises), C1/C4 and the Desk app (display).
- **Change 2.** `Patcher.apply_cell_ops(src, ops, dst, *, file_id: FileId | None = None)`.
  **Kind.** additive (keyword with a default). **Why.** `PatchReport.file_id` is required, but an empty op
  list (the X5 no-op self test) carries no file id. X2 already accepts the keyword; the Protocol lacks it.
  **Who is affected.** X2, X5.
- **Change 3.** `PatchReport.cells_styled: list[CellRef]` (default empty): styled empty cells an appended
  row copies from its style row. **Kind.** additive. **Why.** X5 must not report them as extra cells; today
  X5 has to recompute them from the op (every cell of the style row inside the table's columns).
  **Who is affected.** X2, X5.

### 1.0.0 - P00, 12 December 2026

Initial contract set: 19 JSON Schemas, OpenAPI 3.1 Desk API (43 operations), 15 MCP tools, pydantic
models (`desk/types.py`), Protocol stubs (`desk/interfaces.py`), generated TypeScript types.

Security revision before the freeze (still 1.0.0, nothing had been merged): shared `LibraryPath` and
`FileName` types on every path and name field and on the `listLibrary` `path` parameter; `ChangeSetDraft`
loses `on_behalf_of`; `InstructionEvidence` becomes a reference (`decision_id` or `work_item_id`) and the
server-filled `ResolvedInstruction` lives in `ChangeSet.instructions`; `WorkbookEvidence` names file,
version, sheet and cell only; new types `MediaType`, `Tag`, `Cursor`, `PrincipalRef`, `WorkItemKind`;
new reason codes `invalid_library_path`, `path_outside_folder`, `folder_access_denied`,
`instruction_not_found`; typed route parameters; `ChangeSetApplier` protocol and `user_can_read` /
`resolve_in_folder` requirements in `desk/interfaces.py`. See "Security rules" in README.md.

## 1.0.0 security revision 2 (before freeze)

- `LibraryProvisioner.user_can_read` replaced by `user_folder_access`, returning `FolderAccess`
  (pinned Nextcloud file id, storage, owner, read/write/share). `set_acl` takes the pinned file id.
- `DeskFolder` gains required `nc_file_id` and `access` ("read" | "write"): the desk never gets more
  access than the attaching user, and folders are addressed by id, not path.
- Separation of duties written into `ChangeSetApplier`, `InstructionEvidence` and `ChangeSet.on_behalf_of`:
  instruction references must belong to the employee's claimed work item; cited people cannot approve.

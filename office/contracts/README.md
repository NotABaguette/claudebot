# Forge Office contracts

Contract version **1.0.0** (package P00). Frozen: every other package builds against these shapes.
To change one, follow [CHANGES.md](CHANGES.md).

## What is here

| File | Root type | Also defines (named, with examples) | Used by |
|---|---|---|---|
| `values.schema.json` | `CellValue` | `Amount`, `DateValue`, `Money`, `LocalizedText`, `MessageTemplate`, `CellAddress`, `RangeAddress`, `Reason`, `Actor`, `Principal`, `ModelInfo`, `ReaderInfo`, `FileVersionRef`, `DocumentRef`, `Box` | everyone |
| `ops.schema.json` | `Op` | `ChangeOp`, `RestoreFileOp`, `ResolvedOp`, `OpResolution`, `ProposedValue` | X2, X6, W8, C1, C4, M1 |
| `workbook_model.schema.json` | `WorkbookModel` | `TableModel`, `Link`, `Fingerprint`, `EngineSelfTest` | X1, W3-W9, X5, M1, R4 |
| `rule.schema.json` | `Rule` (14 kinds) | `RuleViolation`, `Support` | W2, W6, W8, K1, R4 |
| `impact_report.schema.json` | `ImpactReport` | | W8, C1, R2, M1 |
| `model_diff.schema.json` | `ModelDiff` | | W7, W9, R4 |
| `change_set.schema.json` | `ChangeSet` | `ChangeSetDraft`, `PreviewResult`, `ProposeResult`, `ChangeSetStatus` | C1-C4, M1, R2 |
| `citation.schema.json` | `Citation` | | P3, C1, C2, R2 |
| `extraction.schema.json` | `Extraction` | `ExtractedField` | P3, M1 |
| `desk.schema.json` | `Desk` | `AiEmployee`, `DeskCreate`, `Threshold`, `AutonomyEntry` | DK1, DK2, A1, R5 |
| `finding.schema.json` | `Finding` | `OpenFindingRequest` | K1, H1, W9, R3 |
| `decision.schema.json` | `Decision` | `DecisionAction` | C3, R1, A1 |
| `event.schema.json` | `Event` | `AuditEntry`, `Checkpoint`, `ForgeTriggerPayload` | S3, A1, B1 |
| `eval_example.schema.json` | `EvalExample` | | V1 |
| `shadow_comparison.schema.json` | `ShadowComparison` | | V2 |
| `check_result.schema.json` | `CheckResult` | `Proof`, `PatchReport`, `HygieneResult`, `CheckerVerdict` | C1, C2, X5, X6 |
| `library.schema.json` | `FileInfo` | `LibraryEntry`, `LibraryPage`, `FileVersion`, `Checkout`, `InspectResult`, `HumanChange`, `WorkbookStatus` | NC1, NC2, H1, M1 |
| `work_item.schema.json` | `WorkItem` | `NextItemsRequest`, `WorkItemList`, `CompleteItemRequest`, `AskHumanRequest`, `AskHumanResult` | B1, M1 |
| `metrics.schema.json` | `DeskMetrics` | `MetricValue` | Q1, V2, R3 |
| `openapi.yaml` | Desk API (OpenAPI 3.1, all types under `components/schemas`) | | A1, R0-R5 |
| `mcp_tools.json` | The 15 MCP tools for AI employees | | M1, F8 |
| `examples/<schema>/{valid,invalid}/<Type>.<case>.json` | One document per file; `<Type>` is a named type of that schema | | tests, T1, R0 mock server |

Every schema file is JSON Schema 2020-12, self-contained (`$defs`), with `$ref` to its root type and
`x-named-types` listing the types examples may target (`#/$defs/<Type>`).

## Single source and generation

All of the above is generated from `office/desk/desk/types.py` (pydantic v2) and
`office/desk/desk/contractgen/` (API routes and MCP tool list):

```
cd office/desk && uv run python -m desk.contractgen          # write office/contracts/*
cd server && npm run gen:types                               # write web/src/office/contract.gen.ts
```

Tests fail when a committed file differs from what the generators produce
(`test_generated_contracts_are_in_sync_with_types`, `scripts/gen-types.test.mjs`).
Python code imports the models from `desk.types`; TypeScript imports from `src/api/types.ts`
(`import type { ChangeSet } from "./api/types"`). In-process Python seams (Protocols and the
internal dataclasses they exchange) are in `office/desk/desk/interfaces.py`.

## Conventions every package relies on

- **Names.** `snake_case` English JSON fields; enum values are lower-case slugs. Text as written in a
  workbook or document (any script) is kept verbatim in `raw`, `header`, `as_written`,
  `text_as_written`, `value` of `TextValue`; nothing is normalised in place.
- **Numbers.** Money and every exact number is a decimal string matching
  `^-?(0|[1-9][0-9]*)(\.[0-9]+)?$` with ASCII digits (`DecimalStr`). JSON floats are refused there.
  Ratios and confidences are JSON numbers in [0, 1]. A bot's `ProposedValue.value` may also be a JSON
  integer; a float is refused.
- **Times.** RFC 3339 with an offset (`2026-03-15T09:12:00+04:00`); naive timestamps are refused.
  Dates are ISO Gregorian; the source calendar travels next to them (`DateValue.calendar`).
- **Identifiers.** Prefixed: `dsk_` desk, `fld_` attached folder, `fil_` file (stable across moves,
  renames and versions), `fv_` file version, `mv_` model version, `rul_` rule, `cs_` change set,
  `imp_` impact report, `chk_` check result, `dec_` decision, `fnd_` finding, `cit_` citation, `ext_`
  extraction, `emp_` AI employee, `evt_` event, `evx_` eval example, `shc_` shadow comparison, `hch_`
  human change, `itm_` work item, `cko_` checkout, `fgi_` Forge instance. Body: `[0-9A-Za-z][0-9A-Za-z_-]{0,63}`
  (ULIDs recommended). People are Keycloak subject ids.
- **Model-local ids.** Tables, columns, keys, links, regions and unresolved items have ASCII slug ids
  (`^[a-z][a-z0-9_]{0,63}$`) that stay the same across model versions while the item is unchanged.
  Persian and Arabic headers get ids like `col_b`; the header text is in `header`. Rule ids are
  `rul_` plus a content hash, so a confirmation survives re-discovery of an unchanged rule.
- **Addressing.** Bots address rows by table id and key (`RowKey`: key column id to key value as
  written, at least one entry) and columns by column id. Only `set_cell` names a cell, and only an
  input cell outside a table. The resolver (X6) turns these into `ResolvedOp` cell writes.
- **Cells and ranges.** `CellAddress {file_id?, sheet, cell}` and `RangeAddress {file_id?, sheet, range}`
  with A1 references; `file_id` is omitted when the workbook is clear from context and set whenever a
  document spans workbooks (impact reports always set it in `direct` and `dependents` groups).
- **Page boxes.** `Box` is in normalised page coordinates: fractions of width and height, origin top-left
  of the page as displayed (after rotation). Pages are 1-based.
- **Reasons.** Every machine-readable failure, warning, tier reason, hold and op issue is a `Reason`
  with a `ReasonCode` (an enum the Desk app translates). `OpIssue` in PLAN is this shape.
- **Messages for people.** `MessageTemplate {key, params}`; the app renders it in en/fa/ar using the
  workbook's own header names passed in `params`. `LocalizedText` holds model-written display text.
- **Strictness.** Every object refuses unknown fields. Top-level stored documents carry
  `schema_version: 1`.
- **Data kind.** Every metric carries `data_kind` (`production`, `synthetic`, `public`). Evaluation
  examples are `production` only; synthetic data is never stored as an example.

## Decisions later packages must know

1. **Rule expression grammar** (W2, W6): see the `Rule` description in `rule.schema.json`
   (`expr`, `cond`, functions `round abs min max coalesce prev`, `present()`, `empty()`, `in [...]`).
   Expressions reference column ids of the rule's table only. Cross-table equality uses `Quantity`
   (`cell`, `aggregate` with optional `group_by`, keyed `column`).
2. **Canaries are invisible on the wire.** `Decision` and `ChangeSet` have no canary flag (an
   invalid example proves it); Q1 keeps canary state in its own table. Mutants are change sets with
   `purpose: "mutation"` and never reach `waiting_approval`.
3. **`restore_file` is service-only.** It is a `ChangeOp` but not an `Op`, so the MCP input schema
   cannot carry it.
4. **`ProposedValue.evidence` may be empty in the schema**; the evidence check (C1) rejects a new value
   without evidence with reason `missing_evidence`, so the bot gets a reason, not a schema error.
5. **Impact report dependents** are grouped by workbook and sheet; each cell lists values per source
   (`cached`, `libreoffice`, `aspose`) with `moved` and `engines_agree`. Groups may be truncated
   (`count` is exact). Rule results use the same split as W2's `compare` (`RuleResults`).
6. **Thresholds** are a list with scopes (desk, workbook, table, column); the most specific wins.
   Desk `single_approver` is computed by the server and recorded on every approval.
7. **The typed key figure** is never sent to the client: `KeyFigure` names where the figure is;
   `Approval.typed_figure_ok` records the server's check.
8. **Event payloads** (`Event.data`) are flat: scalars or lists of scalars, never document text beyond
   short labels. Agreed keys per type:

   | Type | `data` keys |
   |---|---|
   | `change_set.created` | `task_type`, `files` (file ids), `ops` (count) |
   | `change_set.state_changed` | `from_state`, `to_state`, `tier`, `reasons` (codes) |
   | `decision.created` / `decision.updated` | `kind`, `status`, `tier`, `escalation_level` |
   | `finding.opened` / `finding.updated` | `source`, `severity`, `status`, `rule_id` |
   | `file.version_added` | `file_id`, `version_id`, `by_ai` (bool), `change_set_id` |
   | `human_change.recorded` | `file_id`, `cells` (count), `overwrote_ai` (bool), `structural` (bool) |
   | `onboarding.progress` | `file_id`, `stage`, `progress` (0-100 integer), `error` |
   | `model.version_saved` | `file_id`, `model_version_id`, `classification` |
   | `model.item_reviewed` | `model_version_id`, `entity`, `item_id`, `status` |
   | `autonomy.changed` | `file_id`, `task_type`, `from_level`, `to_level`, `reason` (code) |
   | `employee.activity` | `employee_id`, `activity` (`run_started`, `run_finished`, `proposed`, `asked`, `idle`, `stopped`), `run_id` |
   | `extraction.completed` | `extraction_id`, `status`, `doc_type` |
   | `work_item.changed` | `item_id`, `kind`, `status` |
   | `desk.changed` | `change` (`created`, `roles`, `folders`, `thresholds`, `settings`, `team`) |
   | `audit.checkpoint` | `seq`, `root_hash` |

9. **Audit hash.** `AuditEntry.hash = sha256(prev_hash || canonical JSON of event)`; canonical JSON is
   `json.dumps(event.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
   encoded UTF-8. The first entry's `prev_hash` is 64 zeros.
10. **MCP output schemas are large** (the workbook model's is about 80 KB). They are in the contract
    for validation; whether M1 sends `outputSchema` in `tools/list` depends on whether the harness puts
    it in the model's context (see open points in `office/README.md`).

## Security rules (from the P00 security review; binding on every implementation)

1. **One path type, one name type.** Every library path in every shape and route parameter is a
   `LibraryPath`; every file or folder name is a `FileName` (one segment of a `LibraryPath`). A segment
   is 1-255 characters, is not `.` or `..`, and has no `/`, no `\`, no C0/C1 control character
   (U+0000-U+001F, U+007F-U+009F) and no bidi embedding, override or isolate (U+202A-U+202E,
   U+2066-U+2069). A path joins one or more segments with single `/`: no empty segment, no leading or
   trailing `/`, at most 1024 characters. A folder's root is `path: null`/absent, never `""`.
   Attach paths (`AttachFolderRequest.path`, `DeskCreate.attach_path`, `DeskFolder.path`) are relative
   to the user's Nextcloud root, without a leading `/`.
2. **NFC: rejected, not normalised.** Paths, names and tags must already be Unicode NFC; non-NFC input
   is refused (`invalid_library_path`), so the string checked is the string stored and audited. JSON
   Schema has no keyword for this; the schemas carry `x-unicode-normalization: NFC` and every consumer
   must check it (pydantic does).
3. **One regular expression, every engine.** The patterns use no lookaround and only `\xHH`/`\uHHHH`
   escapes, so pydantic (Rust regex), Python `re` and ECMAScript agree. One known quirk: Python's `$`
   also matches before a final newline, so Python `jsonschema` accepts `"Books\n"`; pydantic, ECMAScript
   and the server reject it. Python code validates with pydantic or `re.fullmatch`, never `re.search`.
4. **Schema validation is not the security boundary.** At the moment of every library access the
   server canonicalises the folder root plus the relative path again and checks the result lies inside
   the desk's attached folder (`LibraryClient.resolve_in_folder`; the C4 applier `ChangeSetApplier`
   does this at apply time for every destination of `add_file`, `move`, `rename` and `tag`). On failure
   the whole change set is refused with `path_outside_folder`.
5. **Bots never assert who a human is.** No MCP input contains an actor, principal, on-behalf-of,
   approver or quote field (a test walks every input schema). `ChangeSetDraft` has no `on_behalf_of`:
   the server derives `ChangeSet.on_behalf_of` from the work item or decision the bot is acting on.
   `InstructionEvidence` from a bot is only a reference (exactly one of `decision_id` or `work_item_id`);
   the server resolves it within the desk (`instruction_not_found` otherwise) and stores who, what and
   when in `ChangeSet.instructions` (`ResolvedInstruction`). `WorkbookEvidence` names a file version and
   cell only; hash, name and path for display are filled by the server. Actor ids everywhere are filled
   from the authenticated caller or the stored record.
6. **Folder attach authorisation.** Before attaching (`attachFolder`, `createDesk` with
   `attach_existing`) the server verifies, as the calling user with that user's own credential and never
   a service account, the user's permissions on the folder (`LibraryProvisioner.user_folder_access`).
   Without read access it answers 422 with `folder_access_denied`, also for a folder that does not exist.
   The folder is then pinned by its Nextcloud file id (`DeskFolder.nc_file_id`), which every grant and
   later access uses instead of the path. The desk never gets more than the attaching user has: write only
   if the user can write (`DeskFolder.access`), otherwise the folder is read-only to the desk and change
   sets touching it are refused; share rights are never granted to service accounts beyond the user's.
8. **Separation of duties.** An instruction reference is accepted only for a work item the proposing
   employee has claimed, or a decision belonging to it. The maker, `on_behalf_of` and every person in
   `instructions[].by` are barred from approving that change set (escalation approvers take over if no
   one else is eligible).
7. **No free-form string parameters.** Every OpenAPI query, path and header parameter reuses a contract
   type or has a pattern or enum (a test enforces it). `ExternalWorkbook.target` is the one verbatim
   path-like string; it is untrusted display text and never used to reach the library.

## Fixture manifests (T0, T1)

`test_fixture_manifest_shapes_follow_contracts` validates, when `office/fixtures/{purchases,structure}/manifest.json`
exist, every value under these keys anywhere in the manifest: `expected_model` (WorkbookModel),
`expected_models` (object of WorkbookModel), `expected_rules` (list of Rule), `expected_model_diff`
(ModelDiff), `expected_impact_report` (ImpactReport).

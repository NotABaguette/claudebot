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
2. `cd office/desk && uv run python -m desk.contractgen` and `cd office/review && npm run gen:types`.
3. Add or update a valid and an invalid example under `examples/` for the changed type.
4. `uv run pytest -q` in `office/desk` and `npm test && npm run typecheck` in `office/review`.
5. Move the entry to "Accepted" with the new version number.

Adding a Python dependency is not a contract change.

## Proposed

### W1, 12 December 2026: reference details on `Ref` and `ParsedFormula` (not blocking)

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

## Accepted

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

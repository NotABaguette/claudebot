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

### L1 reason codes for model calls - L1, 12 December 2026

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

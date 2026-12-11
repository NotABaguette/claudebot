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

(none)

## Accepted

### 1.0.0 - P00, 12 December 2026

Initial contract set: 19 JSON Schemas, OpenAPI 3.1 Desk API (43 operations), 15 MCP tools, pydantic
models (`desk/types.py`), Protocol stubs (`desk/interfaces.py`), generated TypeScript types.

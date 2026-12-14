# Forge Office

On-prem digital employees for Excel and PDF work in Persian, Arabic and English. Design:
[`docs/office/DESIGN.md`](../docs/office/DESIGN.md). Engineering plan and work packages:
[`docs/office/PLAN.md`](../docs/office/PLAN.md).

## Layout

```
office/
  contracts/   JSON Schemas, OpenAPI, MCP tool list, examples, CHANGES.md   (P00; frozen)
  fixtures/    synthetic workbooks and PDFs with manifests                  (T0, T1)
  desk/        Python package "desk": the Desk service                      (P00 skeleton; waves 1-6)
  review/      Desk app (React, Vite, TypeScript)                           (P00 skeleton; R0-R5)
  eval/        synthetic round-trip suite, benchmark runners, scorers       (G1)
  bench/       harness runner                                                (F10)
  deploy/      Compose files and Ansible roles                               (D1)
  dev/         local end-to-end stack                                        (E1, NC1)
```

## Office tools for Forge teams (Nextcloud): what works now

The vertical slice: a team bot asked in chat reads and edits Nextcloud files through the Desk's MCP tools and
reports back. Setup and the security model are in docs/SETUP.md ("Office tools for teams").

- `desk/desk/nc/`: NC1 Nextcloud client (WebDAV + OCS) and where its account comes from (Forge, per call).
- `desk/desk/pipeline/`: read, convert, create and edit (X1 reader, X2 patcher, P1 text) with ETag guards.
- `desk/desk/quality/`, `desk/desk/ledger/`: checks after every write; the append-only, hash-chained ledger.
- `desk/desk/mcp/tools.py`, `desk/desk/api/app.py`: the office_* MCP tools at /mcp, /api/v1/health, /api/v1/ledger.
- `deploy/compose.yaml` runs the Desk (`desk-api`) and the co-editing relay in production; `dev/compose.yaml` (dev Nextcloud + Desk).
- Forge side: `server/src/officedesk.ts`, `server/src/officeconnect.ts`, Settings → Office in the web app.

Not built yet: the change-set flow in contracts/mcp_tools.json (propose_change_set and the rest; the office_*
tools neither replace nor reuse those names), Nextcloud locks, version labels, tags and notifications (NC1
methods that raise NotImplementedError), and the Desk API image in the offline bundle.

## Working on a package

```
cd office/desk   && uv sync && uv run pytest -q && uv run ruff check . && uv run ruff format --check .
cd server        && npm run -s typecheck && npm test && npx vitest run -c vitest.web.config.ts
```

Optional dependency groups for each area are declared in `office/desk/pyproject.toml`
(`uv sync --extra xlsx`, `--extra pdf`, `--extra db`, `--extra api`, `--extra mcp`, `--extra llm`).
Test markers: `aspose`, `abbyy` (skipped without the library and licence), `container`, `slow`.

Read [`contracts/README.md`](contracts/README.md) before writing code that produces or consumes any
shared shape. Import wire types from `desk.types`, in-process seams from `desk.interfaces`, and
TypeScript types from `review/src/api/types.ts`. Never hand-edit generated files.

## P00 Contracts and skeleton: what was built

- `office/desk/desk/types.py`: pydantic v2 models for every wire shape (233 models, all fields
  documented), contract version 1.0.0.
- `office/desk/desk/contractgen/`: generator for 19 JSON Schemas (2020-12), `openapi.yaml`
  (OpenAPI 3.1, 43 operations under `/api/v1`) and `mcp_tools.json` (the 15 tools of PLAN, none of
  which writes, deletes, moves, renames, uploads, shares or approves).
- `office/desk/desk/interfaces.py`: runtime-checkable `Protocol` stubs for the 19 interfaces of PLAN
  (`Normalizer` ... `Queue`), the internal dataclasses they exchange (`CellRecord`,
  `WorkbookStructure`, `RecalcResult`, `ParsedFormula`, `Region`, `RuleResult`, `Diff`, `StepSpec`,
  `PageRead`, `Job` ...) and typed errors carrying a `Reason`. Extra: `LibraryProvisioner` for NC1's
  provisioning calls.
- `office/contracts/examples/`: 63 valid and 42 invalid example documents (Persian and Arabic text,
  both digit sets, Jalali dates, the T1 purchases story); at least one of each per schema.
- Empty subpackages `desk/{normalize,xlsx,model,pdf,store,nc,llm,desks,pipeline,ledger,quality,api,mcp}`,
  plus `migrations/` and `docker/` folders, for the packages that fill them.
- `office/review/` (retired by FW0): the Office screens now live in Forge's web app under
  `server/web/src/office/`; `contract.gen.ts` is generated from `openapi.yaml` by `cd server && npm run gen:types`.
- Tests: `office/desk/tests/test_contracts.py`, `test_interfaces.py`;
  `server/web/scripts/gen-types.test.mjs`.

### Not built in P00

Any implementation behind the interfaces; the mock server, routing, i18n and screens of the Desk app
(R0-R5); database tables (S1); fixtures (T0, T1).

### Open points

1. **MCP output schemas in the model's context.** `mcp_tools.json` holds full output schemas (the
   workbook model's is about 80 KB; all input schemas together about 42 KB). If the pinned harness
   includes `outputSchema` from `tools/list` in the prompt, M1 should omit it on the wire and validate
   server-side only. F2/F10 should measure this.
2. **Desk API for bots.** Preview and propose exist only as MCP tools, not as HTTP routes. E1's
   scripted bot should use the MCP server; if a test needs HTTP, add the routes through CHANGES.md.
3. **Checkout download route.** `Checkout.download_path` points at `/api/v1/checkouts/{id}/content`,
   served by M1 (`desk/api/checkout.py`) with the employee's bearer token; it is not in `openapi.yaml`
   because people never use it. A1 and M1 should agree where it is mounted.
4. **Event payload keys** are agreed in `contracts/README.md` but typed loosely (`data` is a flat map).
   If R1/R3 need stricter typing, propose per-type payload models.

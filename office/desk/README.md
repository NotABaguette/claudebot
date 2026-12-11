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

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

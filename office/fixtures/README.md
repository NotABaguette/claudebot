# Forge Office fixtures

Synthetic workbooks and PDFs used to test the Desk service (PLAN packages T0 and T1).
Every name, company, bank, IBAN and amount here is invented. No figure computed on these
files is a measurement of accuracy on company files (PLAN section 1, data integrity).

## Layout

```
office/fixtures/
  _lib/            shared generator code: raw OOXML writer, VBA project writer, PDF helper,
                   calendar and digit helpers, manifest helpers
  structure/       T0: one small file per structure, generate.py, manifest.json
  purchases/       T1: purchases and logistics workbooks, history, expected models and reports
  lo_smoke.py      LibreOffice headless smoke test for any manifest
```

## Regenerating

The generators are self-contained `uv` scripts (PEP 723 headers with pinned dependencies);
they need no project install and touch nothing outside their own folder.

```
uv run --python 3.12 office/fixtures/structure/generate.py
uv run --python 3.12 office/fixtures/purchases/generate.py
```

`--python 3.12` is needed only because the repository root pins an older interpreter in
`.python-version`. Output is byte-identical on rerun on the same machine: zip members carry a
fixed timestamp and order, reportlab runs in invariant mode, and all randomness uses fixed
seeds. Deflate output could differ on a machine with a different zlib build; the manifests
record a SHA-256 per file and per package part, so such a drift is visible at once.

## LibreOffice smoke test

```
uv run --python 3.12 office/fixtures/lo_smoke.py office/fixtures/structure/manifest.json office/fixtures/purchases/manifest.json
```

The test copies each workbook (with its sibling workbooks so external links resolve), removes
every cached formula value, converts it with `soffice --headless` under a throwaway profile set
to always recalculate, and compares every formula LibreOffice computed with the value the
generator cached. It exits 2 and says "NOT RUN" when `soffice` is absent. On macOS it cannot run
inside the Claude Code sandbox (LibreOffice needs XPC services); run it in a normal shell.

## Why raw package parts

Structures that Python libraries cannot author, or cannot author deterministically, are written
as raw OOXML parts by `_lib/ooxml.py`: shared formulas with cached values, table objects with
calculated columns and structured references, external-link parts with cached sheet data,
x14 extended conditional formats, pivot caches, inline and rich-text strings, RTL sheet views,
comments with their VML drawing, and the XML-bomb part. `_lib/vba.py` writes a real VBA project
(MS-CFB compound file with MS-OVBA compressed module source; oletools parses it).

## Manifest shapes and the P00 contracts

The T0 manifest uses its own documented shape (its `schema` field says so). In T1 every expected
model, rule, model diff, op and impact report is written in the `office/contracts` v1 shape as
merged in P00 (security-revised) and validates against `workbook_model.schema.json`,
`model_diff.schema.json`, `ops.schema.json` and `impact_report.schema.json` (33 objects, 0 errors).
Fixed fixture identifiers (`dsk_fixture`, `fil_purchases`, `mv_purchases_v6`, ...) and one fixed
timestamp keep the output deterministic. Gaps against the contracts are listed in the T1 section.

## T0 structure fixtures (`structure/`)

Built: 19 workbooks and 6 PDFs, `manifest.json`.

| File | Structure |
|---|---|
| `plain_table.xlsx` | plain range, shared formula group, SUM total, frozen pane |
| `table_object.xlsx` | table object with two calculated columns (structured references) and a totals row |
| `rtl_sheet.xlsx` | right-to-left sheet with a Persian name, referenced from an LTR sheet by quoted name |
| `persian_arabic_text.xlsx` | Persian and Arabic text, ZWNJ, RLM/LRM, tatweel, harakat, ي/ی and ك/ک lookalikes |
| `digits_as_text.xlsx` | numbers stored as text in Persian, Arabic-Indic and mixed digit sets, Toman, slash decimal |
| `merged_cells.xlsx` | title block, two-row merged header, vertical merge in data |
| `conditional_formatting.xlsx` | cellIs, expression, colour scale, data bar with x14 extension, x14-only 3Stars icon set |
| `data_validation.xlsx` | list from range, list from defined name, literal list, whole, date, custom |
| `defined_names.xlsx` | constant, range, formula, sheet-scoped, hidden and print-area names |
| `chart.xlsx` | bar chart with cached categories and values |
| `pivot.xlsx` | pivot table with cache definition and records |
| `image.xlsx` | embedded PNG in a drawing |
| `comments.xlsx` | comments (English, Persian, Arabic) with VML legacy drawing |
| `macro.xlsm` | macro-enabled workbook with a VBA project part and code names |
| `rich_text.xlsx` | rich-text shared strings |
| `inline_strings.xlsx` | inline strings, inline rich text, preserved whitespace |
| `dates.xlsx` | serial dates in several formats, text dates (ISO, d/m/y, month name, Jalali, Hijri), 1900 leap bug |
| `errors.xlsx` | every error value from formulas and as literals |
| `xml_bomb.xlsx` | nested-entity DOCTYPE in the shared strings part; must be rejected, never opened |

| PDF | Text layer | Content |
|---|---|---|
| `invoice_en.pdf` | clean | English tax invoice, AED, VAT 5% |
| `invoice_fa.pdf` | clean | Persian invoice, Persian digits, Jalali date, Rial, VAT 10% |
| `invoice_ar.pdf` | clean | Arabic invoice, Arabic-Indic digits, Hijri date, AED |
| `invoice_fa_broken_textlayer.pdf` | broken | same Persian invoice drawn in visual order with the ToUnicode maps removed: renders correctly, extracts as control-character mojibake |
| `invoice_scan.pdf` | none | image-only Persian invoice at 150 DPI with noise, blur and 0.8 degree skew |
| `bank_statement.pdf` | clean | English statement with a bilingual heading, IBAN and a running balance |

Manifest per workbook: features, file and part SHA-256, fingerprint counts per sheet (cells,
formulas, shared groups, errors, merges, validations, conditional formats, tables, charts,
images, pivots, comments), defined names, external links, macros, every non-empty cell with its
formula and cached value, and a feature-specific `expected` block. Per PDF: features, text-layer
kind, expected gate result, expected fields (numbers, dates, totals) and every placed word with
its box in logical order.

Findings from building T0:

- pdfium (pypdfium2) re-orders right-to-left text itself, so a visual-order text layer alone is
  read back correctly by it. The broken fixture therefore also drops the ToUnicode maps, which is
  what legacy Persian generators produce and what defeats every extractor.
- The clean RTL text layers use Arabic presentation forms (shaped by arabic-reshaper and drawn
  glyph by glyph in logical order); NFKC folds them to base letters. Brackets are mirrored.
- Two engine disagreements are recorded in `errors.xlsx` (`engine_disagreements`): Excel gives
  `#NUM!` for `=SQRT(-1)` where LibreOffice 26.2 gives `#VALUE!`, and LibreOffice reads a literal
  `#REF!` in formula text as `#NAME?`.

Not built: an Excel-authored round trip (no Excel on the build machine), Aspose.Cells checks
(X3's job), and a signed VBA project.

## T1 purchases and logistics fixtures (`purchases/`)

A fictional Dubai trading company buying from 30 suppliers (AED, USD, EUR, IRR and Toman) across
six months. `dataset.py` holds the records and seeded faults, `build.py` writes the workbooks,
`analysis.py` computes the rules, the dependency graph and value diffs, `contract.py` converts to
the P00 shapes, and `generate.py` writes everything. Expected values, rule results and impact
reports are computed from the same records the workbooks are built from. LibreOffice recomputes
every formula in all ten workbooks to the cached values (lo_smoke).

| File | Content |
|---|---|
| `Purchases.xlsx` | Suppliers, Items, Categories, FX, PO, PO_Lines, Shipments, Invoices, Payments, Summary. 6,262 formulas; tables `tblLines` (1,210 lines: Amount = Qty x Price, Rate by XLOOKUP into `tblFX`, Amount_AED), `tblPO` (COUNTIFS/SUMIFS by structured reference), `tblFX`; per-supplier running balance in Payments; Summary by SUMIFS with defined names (`OrderedTotal`, `SupplierCodes`, `ReportDate`, `SelectedCurrency`, `VATRate`), a check cell and an INDIRECT currency selector |
| `خرید.xlsx` | same book, Persian sheet names and headers, RTL, Jalali PO dates as text in Persian digits, Jalali invoice dates in Latin digits, Persian status words |
| `مشتريات.xlsx` | same book, Arabic, RTL, Hijri (Umm al-Qura) dates as text in Arabic-Indic and Latin digits |
| `Logistics.xlsx` | Carriers, Freight (INDEX/MATCH and SUMPRODUCT into `[1]PO`, `[1]PO_Lines`, `[1]Shipments`; landed cost), Dashboard (`[1]Summary!$C$35`); one external link to `Purchases.xlsx` with cached sheet data |
| `history/Purchases.v1..v6.xlsx` | month-end versions: rows added, statuses advancing; column Incoterm inserted into `tblPO` in v5. `Purchases.xlsx` is a byte copy of v6 |
| `expected/model_{en,fa,ar,logistics}.json` | WorkbookModel: sheets, tables and columns (type, role, locale, R1C1), keys, links with orphan and lookalike exceptions, defined names, formula regions with reads, unresolved items, 58 rules with support and exceptions, fingerprint |
| `expected/model_diffs.json` | five ModelDiffs: v1 to v4 and v5 to v6 `rows_only`; v4 to v5 `structural` (Incoterm added, Lines and Total_AED regions moved, new rule) |
| `expected/precedents_dependents.json` | precedents of 22 listed cells (structured references and names resolved, cross-workbook included), direct dependents, and transitive dependents of five input cells |
| `expected/scenario_S01..S12.json` | change sets as contract ops, with the expected ImpactReport or the expected refusal |
| `manifest.json` | file inventory with SHA-256 and structure counts, faults, variants, history and status transitions, scenario index, sample check values |

Seeded faults (`manifest.json` `faults`) and the rule or check that must catch each one:

| Fault | Where (English book) | Caught by |
|---|---|---|
| 6 invoice Totals that are not Net + VAT | Invoices!H, 6 rows | `rul_r10` row arithmetic, 6 exceptions |
| orphan supplier code SUP-031 on a draft PO | PO!C309 | `rul_r50` referential; link exception `orphan` |
| delivery 3 days before ship | Shipments!E14 | `rul_r70` date order |
| duplicate invoice number SI-25-0005 | Invoices!A5, A224 | `rul_r41` unique; `rul_r23` (the ledger's MATCH finds the first invoice twice); `duplicate_key` refusal in S12 |
| constant typed over a calculated cell (stale rate 3.67) | PO_Lines!J49 | `rul_u03` formula uniformity; `rul_r02` row arithmetic |
| SUM missing the last row | Shipments!K1 | `rul_r32` total coverage |
| category key with Arabic ي where the list has Persian ی (swapped in the Arabic book) | Items!D7 | `rul_r58` with a lookalike note; link exception `lookalike_mismatch` (VLOOKUP gives #N/A) |
| INDIRECT | Summary!C3 | model `unresolved`; ImpactReport `unresolved` when a change reaches FX column B (S04) |

Scenarios: S01 line on an open USD order (Summary, totals and Logistics move; Logistics SUMPRODUCT
ranges do not cover the new row); S02 invoice with Total x10 (R10, R23); S03 line with an unknown
supplier (R24, R25, R30 check cell, R53); S04 USD rate change (1,292 moved cells across both
workbooks, INDIRECT unresolved); S05 Received back to Ordered (R85); S06 shipment appended under the
short SUM (R32); S07 payment appended at the ledger end (running balance restarts: R20); S08 reused
invoice number (R41, R22); S09 constant over a calculated cell, S11 unknown key and S12 duplicated
key, each refused with its reason code; S10 quantity change on an invoiced order (R22, Logistics
moves).

Findings from building T1:

- LibreOffice 26.2 cannot read a shared formula that holds an external-workbook reference: every
  cell gives `#REF!`. The writer therefore emits such formulas one per cell, as Excel does. A
  patcher that writes shared formulas must do the same.
- Logistics formulas keep fixed external ranges (`[1]PO_Lines!$A$2:$A$1211`): appending to
  Purchases silently leaves them short. The impact reports flag this as
  `aggregation_covers_rows` across workbooks, which is the behaviour X5 must reproduce.

Gaps against the P00 contracts (fixture-side choices, for the contracts owner to confirm):

- `ColumnModel.identifier_scheme` is an enum; the ID patterns (`^PO-2025-\d{4}$` ...) are
  written as `other` and kept in the generator's internal model only. A pattern field would help.
- `CompatibilityFeature.feature` slugs used here (`dynamic_array`, `table_object`, `indirect`,
  `jalali_format`, `hijri_format`, `external_link`, `closed_workbook_formula`) are not an enum in
  the contract; the Desk should publish the list.
- Rule expressions (`row_arithmetic.expression`, `running_balance.expression`) use column slugs in
  a small infix syntax (`total == net + vat`, `prev(balance_aed)`); the contract leaves the
  grammar open. Status-transition `allowed` lists the forward order, not only observed pairs.
- Engine values in the impact reports carry only `libreoffice` (computed by the generator and
  confirmed by lo_smoke for the base files); there are no Aspose values.
- Op evidence uses a placeholder work item `itm_fixture_scenario`.

Not built: an Excel-authored copy, Aspose values, and the `uniformity_kept` and
`no_reference_to_empty` integrity failures (no scenario breaks them; the checks are present and
pass).

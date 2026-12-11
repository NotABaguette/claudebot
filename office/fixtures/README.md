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

## Manifest shapes are provisional

P00 (contracts) is being written in parallel. The manifests use the documented JSON shapes
below; each manifest's `schema` field says so. Once `office/contracts/` lands, the expected
model, rule, model-diff and impact-report objects must be aligned to `workbook_model.schema.json`,
`rule.schema.json`, `model_diff.schema.json` and `impact_report.schema.json` (PLAN T1 acceptance).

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

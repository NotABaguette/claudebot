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

## X3 calculation engines (`desk/xlsx/recalc.py`)

`LibreOfficeRecalculator` and `AsposeRecalculator` implement `desk.interfaces.Recalculator`
(`recalculate(files, main, timeout_s, *, key=None) -> RecalcDetails`, plus `recalculate_many`);
`LibreOfficeTracer` and `AsposeTracer` implement `PrecedentTracer`; `compare(a, b)` gives per-cell
`Disagreement`s with a numeric tolerance (`same_value`, `compare_values`, `cached_formula_values`).

Built:

- Every run works on copies in its own temporary directory with its own throwaway LibreOffice profile
  (or Aspose worker process), in a new process session with a hard deadline; on timeout the whole process
  group is killed (`RecalcTimeout`); crashes and non-zero exits are `RecalcError` with the cause, signal and
  a bounded log tail; the directory is always removed. Inputs pass X1's safety checks first; output size,
  log size, file count, link depth and link-cache size are bounded; several runs can go at once (separate
  profiles, a per-recalculator concurrency cap). On Linux an address-space limit can be set per process.
- The LibreOffice profile: recalculate everything on load; never update links (no external file, DDE or
  `WEBSERVICE` fetch); macro security very high, macro execution disabled, VBA neither loaded nor executable;
  HTTP(S)/FTP through a dead proxy; no OpenCL. Aspose never runs VBA and is licensed from a file
  (`$DESK_ASPOSE_LICENSE`); without one it reports itself unavailable.
- Linked workbooks: neither engine follows a link. A linked workbook given in `files` is recalculated first
  by the same engine and its values are written into the external-link cache of the reading workbook's
  copy (what Excel stores after "update links"); the engine then calculates from that cache. A link whose
  target is not given leaves its readers, and everything depending on them (W3 graph), `uncomputed`.
- Values are read back from the engine's throwaway output with the X1 reader (exact `Decimal` from the
  stored text), with per-cell provenance (`libreoffice`/`aspose`). `uncomputed`: `#NAME?` results (unknown,
  add-in or VBA functions), network or DDE functions, reads of unresolved links, missing results, and their
  dependents. `errors` lists computed error values.
- Precedent tracing (LibreOffice): LibreOffice compiles every formula into a throwaway flat ODF copy; the
  references (shared formulas expanded, structured references resolved by LibreOffice, defined names through
  its own name table, external references) are returned as `'Sheet'!A1:B2` / `'[Book.xlsx]Sheet'!A1`.
  W3 `verify` against it: 0 mismatches on 500 sampled `Purchases.xlsx` cells (INDIRECT cell included),
  300 `Logistics.xlsx` cells (external) and 300 cells each of the Persian and Arabic books.
- `docker/recalc-lo.Dockerfile` (Debian trixie, LibreOffice pinned) and `docker/recalc-aspose.Dockerfile`
  (`aspose-cells-python` pinned, licence mounted at run time), both meant to run with `--network none`.
  Neither image was built here.

First-task findings (LibreOffice 26.2.5.2 on macOS):

- Python-UNO cannot be used on this Mac (LibreOffice's bundled Python is killed at launch), so X3 drives
  LibreOffice through `--convert-to` only; tracing uses LibreOffice's compiled formulas (flat ODF), not the
  UNO `queryPrecedents` call. `--convert-to` never updates external links, whatever the profile says, hence
  the link-cache refresh above. Headless conversion never fires `Auto_Open`/`Workbook_Open`, even with macro
  security at its lowest, so the "macros never run" test can only show the negative.
- Recalculating `Logistics.xlsx` against a changed `Purchases.xlsx` works (an appended PO line moves
  `Summary!C35` and `Dashboard!B2` by the same amount).
- Aspose.Cells is not installed here. Its adapter is built against the documented `aspose-cells-python`
  API (`Workbook`, `LoadOptions`, `CalculationOptions`, `calculate_formula`, `save`, `Cell.get_precedents`,
  `License`) and tested only against a FAKE `aspose.cells` (`tests/fake_aspose`: returns cached values,
  computes nothing). Its real behaviour, precedent tracing and agreement with LibreOffice stay unverified
  until the `aspose` tests run with the licence.

Not built: a warm worker pool (each LibreOffice run starts cold, about 2-3 s per workbook); a UNO back-end
for the container (would allow `queryPrecedents` and in-place link updates); evaluation of `INDIRECT`/
`OFFSET` targets in tracing. Tests: `tests/test_x3_recalc.py` (no engine needed) and
`tests/test_x3_libreoffice.py` (marker `container`; skipped when `soffice` cannot run, e.g. inside the
macOS sandbox); `-m aspose` needs the real library and licence.

## X5 post-apply proof (`desk/xlsx/proof.py`)

`prove(before, after, resolved_ops, *, file_id=None, cached_values=None, report=None) -> Proof` and
`self_test(path) -> PatchSelfTest`; `PostApplyProver` implements `desk.interfaces.Prover`.

Built:

- Independent of X2's own checks: the archives are read with X5's own central-directory walker, parts with
  lxml (no DTD, entities or network), cells with the X1 reader, counts with the X1 fingerprint; the expected
  state of every planned cell is rebuilt from the resolved ops alone (writes, appends with their style row,
  filled-down formulas compared in R1C1 with the style row or the table's calculated column, styled empty
  cells of the style row).
- Archive: same members in the same archive and directory order; every member the ops cannot touch is the
  identical raw record (local header, compressed bytes, data descriptor) with an identical directory record
  but the offset; prefix and end-of-directory identical; the members that may change keep their metadata.
  Members that may change: worksheets named by the ops (or by declared cached values), shared strings, the
  workbook part, the table parts an append extends. `calcChain.xml` must be identical, and every chain entry
  on a touched sheet must still name a formula cell.
- Parts: workbook part equal outside `calcPr`, `fullCalcOnLoad="1"` set whenever ops were applied; shared
  strings append-only (existing `<si>` canonically identical, new entries only plain planned texts, each used
  by a planned cell, `uniqueCount` right); table parts equal outside `ref`/`autoFilter ref`, grown exactly by
  the contiguous appended rows; worksheets equal outside `sheetData` and the dimension ref, the dimension
  grown only to the planned cells, row attributes of untouched rows unchanged, appended rows' attributes from
  the style row.
- Cells: every cell outside the plan canonically identical (and, for identical XML, the same expanded
  formula, so a changed shared-formula master names its whole group); planned cells hold exactly the planned
  value (numbers exact, dates by serial in the 1900 or 1904 system), the planned style index and no formula.
  Violations: `extra_cell`, `missing_cell`, `formula_changed`, `style_changed`, `value_mismatch` with the
  cell; `part_changed` with the part (also for workbook, shared-strings, table and archive problems; no part
  for an unreadable result); `count_changed` for the fingerprint counts (merges, validations, conditional
  formats, tables, charts, pivots, images, comments, hyperlinks equal; cells, formulas and errors differing
  by exactly what the plan adds or removes; workbook-level counts and the sheet list equal). Cells of changed
  worksheets outside the plan are named too. At most 500 violations are listed.
- `cached_values` declares formula cells whose cached values C4 injected after the patch: formula and style
  unchanged, value as declared; an undeclared injection is a violation. `report` cross-checks the patcher's
  report (output hash, changed parts, and `cells_styled` once X2's proposal is accepted).
- `prove` never raises for a bad result file: a proof that cannot finish fails closed with a violation.
- `self_test`: a no-op patch (byte copy, proof with no ops) and a reversible patch (one input cell, a number
  if there is one, changed and written back; both proofs pass; X1 content fingerprint and the cell's value
  and style restored; an empty cell right of the used range is the fallback), all in a temporary directory.

Acceptance (synthetic fixtures; these are code tests, not accuracy on company files): the proof passes on
every X2 result tested (the X2 write sets over all 28 T0/T1 workbooks, 14 append, value and escaping
scenarios, 24 random write sets, no-op patches over all 28); it names an extra cell, a changed formula (own
or shared master), a style index, an untouched part (content, or only a local-header time stamp), a count,
a value mismatch, a missing cell, an edited or unplanned shared string, a wrong table ref, a workbook change,
a calcChain change, report mismatches and undeclared cached values; 200 random single-byte mutations of the
records and directory entries of untouched members (180 over 19 small results, 20 over a `Purchases.xlsx`
append) are all caught; `self_test` passes on all 28 fixtures and fails with a patcher that writes an extra
cell or corrupts the archive.

Not built: the shared-strings `count` attribute is not checked (a hint Excel recomputes); empty cells that
an append drops from a pre-formatted empty row outside the style row's cells are accepted; zip64 results are
refused as unreadable (X2 refuses zip64 too). Tests: `tests/test_x5_proof.py`.

## X4 cell diff (`desk/xlsx/diff.py`)

`diff(before, after, recalc_before=None, recalc_after=None, model=None, *, file_id, graph, limits)` returns
a `CellDiffResult`: the `desk.interfaces.Diff` tuples (`direct`, `ripple`, `format_only`, `added`,
`removed`, `parts_changed`, `lookalikes`; contract `CellDiff` records) plus `changes` (`CellChange`: formula
text before and after, where a moved cell was, which of value/formula/format changed, value origin
cached/engine), `structure` (`StructureChange`), `alignments` (per sheet: key, header rows, rows paired,
moved, added, removed, columns added or removed) and `stats`. `CellDiffer` implements `Differ`.

Built:

- Kinds: `direct` (an input value or a formula text changed; a constant typed over a formula), `ripple`
  (formula unchanged, value moved), `format_only` (style only), `added`/`removed` (rows, columns or sheets
  on one side only). `lookalikes` repeats entries whose `lookalike` is set: Arabic/Persian letters
  (ي/ی, ك/ک, heh forms, tatweel, presentation forms), digit sets (Persian/Arabic/ASCII), invisible
  characters (ZWNJ, zero-width, direction marks, no-break space), digits stored as text against the number
  (N1 `parse_amount`, any digit set and separators), Latin homoglyphs. N3 `lookalike_differences` decides.
- Values exact (`Decimal`, text by code point; a date equals its serial so number/date format switches are
  `format_only`); formula text compared separately, equal when A1 or R1C1 text is equal (rows inserted
  above do not change a formula). Formula values from X3 `RecalcResult`s when given (`uncomputed` not
  compared), else from the file's cache; uncached values are not compared (`stats.values_unknown`); cached
  against engine values use X3 `same_value`.
- Alignment: sheets by name, then content (renames), then position. Columns by header (`match_key`), the
  rest by offset from the nearest matched column. Rows of the sheet's keyed table by primary key (model
  `TableModel`, header row located by its key headers so another version's model fits; else a table object
  or an inferred header with the key inferred from a sample), keys folded with `match_key` so a lookalike or
  digit-set edit of a key keeps its row; duplicates first-come first-served. Rows above the header by
  content (difflib), below the table by offset from its last row. No key: rows by number.
- Streaming: both files are read sheet by sheet, row by row, in lockstep; only out-of-place rows are held,
  spilling past `memory_rows` to a temporary SQLite file (JSON rows). All work bounded by `DiffLimits`
  (`DiffLimitExceeded`, a `DeskError` naming the limit; `file_too_large` until CHANGES.md "X4 change 2").
- Parts: every part whose decompressed bytes differ, explained as macros, external links (target, sheets,
  cache), defined names, styles, sheets (added, removed, renamed, visibility, direction, protection), table
  objects, data validations, conditional formats, workbook protection.
- Optional W3 graph of the after version: each ripple gets `explained` (reached from a changed cell or not).

Acceptance (synthetic data; regression results, not accuracy on company files):

- T1 history v1->v6 (five pairs), with the expected model and with no model (inferred keys): rows added per
  table equal the manifest for all five tables in every pair, nothing removed; status changes summed over the
  pairs equal the manifest's transitions exactly (PO 341 in 11 kinds, shipments 156 in 5); the v5 `Incoterm`
  column is one added column (no shifted cells); Payments rows re-sorted by insertion pair by key (moved,
  never edited); master sheets unchanged.
- X2 pairs: written cells are exactly `direct`, an appended `PO_Lines` row is `added` with its formulas; with
  LibreOffice values the ripple of the S01 append equals the manifest's moved cells (`PO!G307:H307`,
  `Summary!C19,F19,C35,F35,C38`), each explained by the graph.
- Lookalikes in Persian, Arabic and English sheets; a 200,000-row pair (a row inserted near the top, edits, an
  append) in flat memory; a full re-sort spilling to disk.

Not built: aligning two keyed tables side by side on one sheet (the largest keyed table drives the rows);
recognising a formula that changed only because columns were inserted between its references (reported
`direct` with both texts); chart and pivot-cache contents (reported as part changes); which change set
wrote a cell (`overwrote_change_set_id`, H1). Tests: `tests/test_x4_diff.py`, `tests/test_x4_t1.py`
(LibreOffice parts marked `container`), `tests/test_x4_memory.py`.

## P1 PDF ingest, text-layer gate, rendering (`desk/pdf/ingest.py`, `textlayer.py`, `render.py`)

`ingest(path | bytes, *, password=None, limits=PdfLimits()) -> PdfDoc`; `page_text(doc, n) -> list[Word]`
(`page_words` gives `PdfWord`s with page-point boxes, line texts and character statistics);
`gate(doc, n) -> GateResult` (`gate_report` gives every finding and metric); `render(doc, n, dpi=300) -> PNG
bytes`; `detect_script(page_text | doc, n)` (N3's `detect_script` on the words). Pages are 1-based everywhere.
Needs the `pdf` extra (pypdfium2, numpy).

**Library: PDFium (pypdfium2) for parsing, words and rendering.** Chosen by running both candidates on the T0
invoices. pdfplumber/pdfminer.six returned Persian and Arabic as reversed presentation forms (`ﺵﻭﺮﻓ` for
`فروش`), `(cid:N)` for unmapped glyphs, and has no text render mode or "no Unicode mapping" signal; it is pure
Python (slower, a second parser). PDFium is Chrome's continuously fuzzed parser, folds presentation forms to
letters, flags glyphs without a usable ToUnicode entry (`FPDFText_HasUnicodeMapError`), gives per-glyph boxes,
render mode and angle, and renders with the same parser and coordinates. Its weakness for Persian: its own bidi
pass re-orders the character list and mirrors some brackets and not others. So order is not taken from PDFium:
words are rebuilt from glyph geometry with a compact UAX #9 (rules W2, W4, W5, W7, N1/N2, L2 run on the visual
sequence, per column segment), and bracket orientation is set by position in the word.

**Coordinates (for `PageRegion` and citations).** Page points: PDF points on the page *as displayed* (CropBox,
after /Rotate), origin top-left, y down (`PdfWord.box_pt`, `PageInfo.width_pt/height_pt`). Normalised: the
same divided by the displayed width and height (`Word.box`, the contract `Box`). A PNG from `render` at `dpi`
shows exactly the displayed page, so pixels = points x dpi / 72. `user_to_display` / `display_to_user` convert
from and to PDF user space. Word boxes are PDFium's loose glyph boxes (advance width by ascent and descent).

**Safety.** By default every PDFium call runs in a fresh worker (`python -I -m desk.pdf.ingest --worker`) with
CPU, address-space (Linux), file-size 0, core 0 and descriptor limits, a minimal environment, a wall-clock
timeout and a cap on the size of its answer; answers are JSON plus PNG bytes, never pickle; crashes, signals and
floods become typed errors. Pre-scan and limits: file bytes, trailer `/Size` and `obj` headers, pages, page side,
objects and characters per page, render pixels (checked before allocating). Forms are never initialised (no
JavaScript, no XFA), nothing is fetched, actions are never followed, attachments never extracted; JavaScript,
OpenAction, Launch, URI, GoToR, SubmitForm, embedded files, XFA, AcroForm and RichMedia are recorded in
`PdfDoc.active_content` and refused with `refuse_active_content=True`. Encrypted files are refused unless a
password is given (owner-password-only files say `opens_with_empty_password=True`; pass `password=""`). Errors:
`PdfMalformed`, `PdfEncrypted`, `PdfLimitExceeded`, `PdfTimeout` (`DeskError`s; `params.pdf_error`, `limit`,
`actual`, `maximum`). Memory: the worker's `RLIMIT_AS` is enforced on Linux (production); macOS ignores it, so
there only the pixel and size limits and the timeout bound a run. `isolate=False` runs the same operations
in-process (tests; no timeout possible there).

**Gate reasons** (`GATE_REASONS`; blocking unless noted): `no_text_layer`, `unmapped_glyphs`,
`control_characters`, `private_use_characters`, `legacy_encoding_mojibake` (Latin-1 letters, or UTF-8 read as
Latin-1), `reversed_rtl_order` (Persian/Arabic words that are known words only reversed, or start with teh
marbuta), `digits_reversed` (dates and grouped amounts valid only reversed), `missing_spaces` (implausibly long
words), `invisible_text` (over 5% of characters in render mode 3/7: an OCR layer of unknown quality),
`hidden_text` (the prompt-injection pattern: any word that adds no pixels, at any share of the page),
`visibility_unverified` (words the visibility test could not settle within its budget: fail closed),
`low_text_coverage` (glyph-like ink not covered by word boxes, after removing text objects and long rules);
notes: `presentation_forms_folded`, `zwnj_missing_suspected`, `rotated_text`. `GateResult.reasons` holds the
blocking codes when not trusted, else the notes.

**The gate is defence in depth, not the trust boundary.** Each round of review found another way to draw text
that a person does not see; the gate closes the ones known, but text-layer words are never trusted on the gate
alone for model input. `GateResult.basis` and `PdfDoc.text_trust` say so (`"text_layer_gated"`). P3 must
cross-check every text-layer word against an independent reading of the rendered page (a vision reader or OCR,
P2) and drop words the rendered page does not show: what a person sees is what the model reads.

**Hidden text.** Visibility is decided per character: switching off the text object that draws a character
(`FPDFPageObj_SetIsActive`) must change some pixel inside that character's own box (1 px of slack for grid
fitting) by at least 48 grey levels, counting only pixels outside every sibling character drawn by the same
objects (a neighbour kerned under it cannot vouch for it; a character left no pixel of its own fails closed as
`visibility_unverified`), and a word is shown only if every character passes. Below 100 DPI (pixel limit), a
unit with a doubtful character is tested once more alone at 100 DPI in a window within the pixel limit, since
grid fitting may draw a thin glyph a pixel into its neighbour. A silent object inside
a word (a white, transparent, clipped or 0.1 pt tail on a visible stem), the clipped part of one object, or
white letters that only erase part of a neighbour are hidden. White, near-white, transparent, clipped and covered
text (under a later shape or image) is caught wherever it sits, also over busy backgrounds. A fake-bold
character's dropped copy masks its glyph, so the copy's object is switched off with it for that character's box
only; every other character the copy's object contributes is tested with that object alone (a copy cannot carry
hidden letters). Units are switched off in batches, one window rendering per batch. A unit joins a batch only
if everything its objects draw (PDFium's full object bounds, mapped through any form XObject matrices, plus
every character box they carry, punctuation and symbol runs included, padded) stays clear of the members'
padded character boxes, and theirs of its own. So a change inside a unit's boxes can only come from that unit.
An object whose bounds PDFium cannot give leaves its words `visibility_unverified`. Declared bounds are not
trusted either: each batch is compared with the same window rendered with everything on (a window rendering
can place a glyph a pixel away from the full page's), and if any pixel changed outside the members' regions
the batch's units are retested one at a time. Type3 text (glyphs are content streams of any size; PDFium
reports them with no font program) and stroked text (render modes 1, 2, 5, 6) are always tested alone.
Packing is greedy in content order and capped at 400 renders per page (the T0 pages need 2 to 7); words left
over are `visibility_unverified` (fail closed). An invisible word (render mode 3/7) counts as an OCR layer only
over a visible scan of text: image objects alone (paths, shadings and text switched off, rendered on a
transparent bitmap) must cover its whole box, ink in glyph-sized 8-connected shapes must be at least 15% of the
box core (all ink at most 60%), spanning half the box width in at most 2 x characters + 2 column runs; and, with
every object drawn except the invisible words' own (so later shapes, images, forms and visible text count), and
in the page as rendered, at least 80% of those glyph pixels must still be ink and that rendering must not be a
fill. Dot screens, specks, flat or light fills, vector textures, half-covered words and scans covered by a later
white or dark shape, image, form or text (glyphs or a wide stroke) fail; anything else is
hidden text, whatever its share. Off-page words and words under 1.5 pt are hidden outright.

`page_words`/`page_text` run the same visibility test and drop hidden and unverified words (lines are rebuilt
from the kept words; `PageText.hidden_stripped` counts them), so a caller that skips the gate still never
passes invisible text to a model. The gate itself assesses the unstripped extraction. Both render at 100 DPI,
lowered to fit `max_render_pixels` (not below 36 DPI, else `PdfLimitExceeded`); `GateReport.metrics` has
`gate_dpi`, `hidden_words`, `unverified_words`, `invisible_unbacked_words` and `visibility_renders`.

**Rendering.** RGB on white, annotations drawn, forms not; PNG with IHDR, pHYs, one IDAT (filter 0, zlib 6),
IEND only; byte-identical across runs, processes and isolated or in-process mode for one PDFium build
(`pdfium_version()` names it; pdfium 159.0.8149.0 with pypdfium2 5.15.2 here).

**Fixtures.** T0's six PDFs plus P1's own, built by `tests/pdf_fixtures/generate.py` (a `uv` script; synthetic
and labelled; byte-identical on rerun except the two encrypted files): visual-order Persian with an intact
ToUnicode (must be trusted and read logically), private-use and Latin-1 ToUnicode maps, reversed ActualText
(letters and digits), words without spaces, a scan under an invisible OCR layer, white, tiny and off-page text,
half text and half image of text, pages rotated 90/180/270 with a CropBox, three pages, two encrypted files,
active content. `manifest.json` records expected verdicts, reasons and word boxes.

Acceptance (synthetic data; regression results, not accuracy on company files):

- Gate: the T0 broken layer is refused (`unmapped_glyphs`, `control_characters`, `legacy_encoding_mojibake`);
  the clean English, Persian and Arabic invoices and the bank statement pass; the image-only scan is refused
  (`no_text_layer`, `low_text_coverage`); every P1 fixture gets its expected verdict and reasons.
- Words: all 61 + 59 + 53 + 79 T0 words found with boxes within 1.4 pt of the manifest (the broken layer's 59
  boxes too, with wrong texts); P1's visual-order page and the rotated, cropped pages match their manifests;
  independently, PDFium's own rendering has ink inside every word box and none outside them.
- Rendering at 300 DPI is byte-identical (two workers, in-process, a separate interpreter).

T0 findings: its generator draws digit tokens left to right without the bidi rules (`۱۴۰۴-۰۸۷` after Persian
letters is displayed `۰۸۷-۱۴۰۴` by any UAX #9 renderer, `۱۰٪` as `٪۱۰`), and draws `100)` in the Arabic
invoice as an opening bracket; the tests compare those tokens order- and bracket-insensitively. Its manifest
keeps a ZWNJ in `شش‌گوش` that is not in the text layer.

Not built: reading order across columns (lines are read across the page; segments of one line are ordered by
the line's direction); in a left-to-right line a number just left of right-to-left words is read as preceding
them (the visual order cannot tell); vertical and rotated text runs are kept in content order (`rotated_text`);
glyphs PDFium cannot map are reported, not repaired; a qpdf structural check; per-document caching (P3 caches
by hash); reading the scan under an OCR layer: the evidence check proves text-like ink of the right extent is
there, not that it says what the words say, so a texture of glyph-sized dark shapes under invisible words still
counts (the synthetic scan fixture passes the 15% threshold with margin up to 20%, so it cannot be raised much
without real scans to tune on). Tests: `tests/test_p1_ingest.py`, `tests/test_p1_textlayer.py`,
`tests/test_p1_render.py`, `tests/test_p1_hidden.py`, `tests/test_p1_hidden_review2.py`,
`tests/test_p1_hidden_review3.py` and `tests/test_p1_hidden_review4.py` (the four security reviews' cases, on
hand-written synthetic PDFs).

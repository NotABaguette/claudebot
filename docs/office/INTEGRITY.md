# Document-integrity desk

A generic engine that checks a set of documents (PDFs) and Excel reports against each other, so a team
can trust the whole chain: every value is read twice with a citation, every rule is data, every document
version is hashed into the ledger, and only a named person can accept an exception or approve a case.

Code: `office/desk/desk/integrity/`. Tests: `office/desk/tests/test_integrity.py` and the MCP test in
`tests/test_office_api.py`. All sample documents are invented (`samples.py`); never use customer data in
tests or fixtures.

## Packs: document types, rules and report mappings as data

A pack is YAML (or JSON). Teams write and edit their own in Forge; a bot can draft one from sample
documents (`draft.py`), but a drafted or bot-saved pack is always `status: draft` and cannot be used for
a case until a named person approves it.

- `document_types`: id, name, `detect` phrases, `fields` (name, type string|number|money|date|code|text,
  labels, unit, required, pattern) and `tables` (columns with labels, stop labels).
- `rules`: `expr`/`math`, `equal` (tolerance or tolerance_pct), `sum`, `date_order`, `fuzzy`, `regex`,
  `check_digit` (iso6346, luhn, mod97), `lookup`. Each compiles to one expression in a small safe language
  (`expr.py`: a hand-written parser and evaluator; no `eval`, no attribute access to Python objects, length,
  depth, list-size and regex limits). Missing data is *unknown*, never a silent pass.
- `reports`: which workbook (glob), sheet, cell → expression, table → rows; unmapped cells are flagged.

Shipped examples: `trade-import` (PI, CI, PL, BL, COO: line math, totals, PI vs CI prices and terms,
CI/PL/BL quantities, packages, weights, CBM, ISO 6346 container check digits, COO vs CI origin, date
sequence, Incoterms, ports, fuzzy party names, HS format), `expense-claim` (claim vs receipts, limits,
period), `contract-invoices` (rate, term, cap, bank IBAN).

## A case

1. `create` with an approved pack; `add` documents and workbooks (each version: sha256 into the ledger).
2. Extraction: pass A (label → text) and pass B (page geometry, or a model as an independent second
   pass). Agreement resolves the value; a disagreement or a missing required field is a check.
3. `check`: each rule records the hashes of the documents it read. A later version makes those checks
   **stale** (and voids any exception on them, and reopens an approved case) until re-checked.
4. Excel reconciliation annotates a **copy** (fills, comments, an Integrity sheet); the original is never
   written.
5. Every blocker is a review item (question, options, recommended choice) → a for_review task with a
   decision card in Forge.
6. `accept_exception` and `resolve_field` need a named person and a reason (≥10 chars); `approve` needs a
   named person and no blockers. Bots have no tool for either.
7. Reports: PDF and xlsx (Summary, Checks, Fields with citations, Reconciliation).

## Surfaces

- HTTP: `/api/v1/integrity/...` on the Desk (bearer gate; `x-forge-user` names the person for human steps).
- MCP: `integrity_packs`, `integrity_pack`, `integrity_case`, `integrity_fields` (read only);
  `integrity_draft_pack`, `integrity_case_create`, `integrity_add`, `integrity_report` (Nextcloud paths;
  reports are saved as new files, never overwriting).
- Forge: `/integrity/...` (server/src/integrity.ts) forwards only these endpoints, adds the office
  connection's key from the vault and names the person (`x-forge-user: app:owner` until per-user sign-in);
  `POST /chats/:id/integrity/:case/review-tasks` puts one for_review task with a decision card per blocker
  on that team's board (once per blocker). Web: More → Integrity (packs with a YAML editor, draft approval,
  cases, add documents, accept with a reason, approve, PDF/xlsx reports, annotated copies).
- Storage: `DESK_INTEGRITY_DIR` (default: `integrity/` beside the ledger).

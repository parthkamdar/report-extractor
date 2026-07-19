# Work Packet 1B — `ingest/parse.py`
**Project:** Report Extractor & Analyser  
**Phase:** 1 — Evidence Store  
**Packet:** 1B of 3 (parse.py only — do not modify store.py or any test file)

---

## Objective
Create the PDF parsing module. Given a path to a PDF, return one `PageContent`
per page with the full page text and any tables found on that page.
Also expose a helper that reads the `.meta.json` sidecar file for a PDF.

No database access. No CLI. No inference calls.

---

## Dependency note
Both libraries below are already installed in the project venv:
- `pymupdf` (imported as `fitz`) — text extraction
- `pdfplumber` — table extraction

If either is missing: `pip install pymupdf pdfplumber`

---

## Files to create
```
ingest/parse.py     ← all code for this packet goes here
```

Do not create or modify any other files.

---

## Data types
Import `PageContent` from `ingest.store` — do not redefine it.

```python
# Already defined in ingest/store.py — import it:
from ingest.store import PageContent

# PageContent is:
# @dataclass
# class PageContent:
#     page:   int                        # 1-indexed
#     text:   str
#     tables: list[list[list[str]]]      # [table_i][row_j][col_k], all str
```

---

## Function signatures (implement exactly these two; no extra public functions)

```python
from typing import Optional
from ingest.store import PageContent

def parse_pdf(path: str) -> list[PageContent]:
    """
    Parse all pages of the PDF at path.
    Return list[PageContent] ordered by page number, 1-indexed.

    Text extraction (PyMuPDF / fitz):
    - Open with fitz.open(path)
    - For each page (0-indexed internally), call page.get_text()
    - Store as text in PageContent; empty string "" if page yields nothing

    Table extraction (pdfplumber):
    - Open with pdfplumber.open(path)
    - For each page, call page.extract_tables()
    - Each table is list[list[str | None]] — coerce None cells to ""
    - Filter out rows where every cell is "" (empty rows are noise)
    - Only include tables that have at least 1 row remaining after filtering
    - Store as tables in PageContent; empty list [] if no tables on page

    Error handling:
    - If a single page fails to parse (either text or tables), log a warning
      to stderr and store PageContent(page=n, text="", tables=[]) for that page
    - Do NOT raise or abort the whole document for a single bad page

    Page count: len(result) must equal the total number of pages in the PDF.
    """

def read_meta(pdf_path: str) -> Optional[dict]:
    """
    Look for a sidecar file at <same directory>/<stem>.meta.json.
    Example: for "/data/docs/ER-Aug25.pdf", look for "/data/docs/ER-Aug25.meta.json"

    Return the parsed dict if the file exists and is valid JSON.
    Return None if the file does not exist.
    Return None if the file exists but contains invalid JSON — log a warning to stderr.
    Do NOT raise.
    """
```

---

## Implementation notes

### Using both libraries on the same file
Open the PDF twice: once with `fitz` for text, once with `pdfplumber` for tables.
Iterate pages in the same order and zip them by page number.
Both use 0-based page indexes internally; add 1 when constructing `PageContent.page`.

### None cells in pdfplumber
`pdfplumber`'s `extract_tables()` returns cells as `str | None`.
Coerce to `str` with `cell if cell is not None else ""`.

### Empty row filtering
After coercing None → "", a row like `["", "", ""]` is noise from PDF grid lines.
Filter it out before storing. A row is empty if `all(cell == "" for cell in row)`.

### Sidecar path derivation
```python
from pathlib import Path
meta_path = Path(pdf_path).with_suffix(".meta.json")
```

---

## Hard constraints
1. No database access of any kind in this file.
2. No third-party libraries beyond `pymupdf` and `pdfplumber` (+ stdlib).
3. Do not redefine `PageContent` — import it from `ingest.store`.
4. Do not add any public functions beyond `parse_pdf` and `read_meta`.
5. Never raise on a single bad page — log and continue.

---

## Acceptance tests
Run: `pytest tests/test_parse.py -v`

The test file is provided and must not be modified.
All tests must pass. The test corpus (3 PDFs) must be present in `docs/`.

Key things the tests verify:
- Pages are 1-indexed and sequential with no gaps
- `text` is always `str`, never `None`
- `tables` is always `list`, even when empty
- All table cells are `str`, never `None`
- AR-FY26.pdf produces exactly 460 PageContent objects
- At least 90% of ER pages have non-empty text
- "EBITDA" and "Novelis" appear somewhere in ER text
- At least one ER page has a table with ≥2 rows and ≥2 columns
- `read_meta` returns correct dict when sidecar exists
- `read_meta` returns None when sidecar is absent or invalid JSON

---

## Definition of done
`pytest tests/test_parse.py` exits 0 with all tests passing.
Return a diff of `ingest/parse.py` only.

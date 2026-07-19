# Work Packet 1C — `ingest/pipeline.py` + `ingest/cli.py`
**Project:** Report Extractor & Analyser  
**Phase:** 1 — Evidence Store  
**Packet:** 1C of 3 (final packet — wires everything together)

---

## Objective
Create the business logic (`pipeline.py`) that orchestrates parse → store,
and a thin CLI wrapper (`cli.py`) with two commands: `ingest` and `list-docs`.

Do not modify `store.py`, `parse.py`, or any test file.

---

## Files to create
```
ingest/pipeline.py      ← business logic
ingest/cli.py           ← CLI wrapper only
```

---

## Dependencies
Already installed: `click`
If missing: `pip install click`

---

## `pipeline.py` — full spec

### Data type to define here

```python
from dataclasses import dataclass, field

@dataclass
class IngestResult:
    ingested: list[str] = field(default_factory=list)  # filenames newly ingested
    skipped:  list[str] = field(default_factory=list)  # filenames skipped (dedupe)
    errors:   list[tuple[str, str]] = field(default_factory=list)  # (filename, error_msg)
```

### Functions to implement

```python
import hashlib
from ingest.store import get_connection, ensure_schema, doc_exists, insert_document, insert_snippet, commit, list_documents, DocumentRecord, SnippetRecord
from ingest.parse import parse_pdf, read_meta

def compute_sha256(path: str) -> str:
    """
    SHA-256 hex digest of the file at path.
    Read in 64KB chunks — safe for large files (the AR is 17MB).
    Return lowercase hex string of length 64.
    """

def ingest_folder(folder: str, db_path: str) -> IngestResult:
    """
    Scan folder for *.pdf files (non-recursive, glob "*.pdf" only).
    Open (or create) the DB at db_path and ensure schema.

    For each PDF found:

    Step 1 — Dedupe:
        Compute SHA-256. If doc_exists → add filename to result.skipped, continue.

    Step 2 — Read metadata:
        Call read_meta(pdf_path). If None, proceed with all metadata fields as None
        (do not error — missing sidecar is allowed).

    Step 3 — Parse:
        Call parse_pdf(pdf_path) → list[PageContent].
        If the result is empty (parse_pdf returned []):
            Log a warning to stderr.
            Add (filename, "parse_pdf returned 0 pages") to result.errors.
            Continue to next file. Do NOT insert anything into the DB.

    Step 4 — Register document:
        Build a DocumentRecord with:
            sha256      = computed digest
            path        = str(absolute path to the PDF)
            filename    = PDF filename only (no directory)
            company     = meta["company"] if meta else None
            quarter     = meta["quarter"] if meta else None
            doc_type    = meta["doc_type"] if meta else None
            ingested_at = UTC now, ISO-8601 format: datetime.utcnow().isoformat() + "Z"
            page_count  = len(pages)
        Call insert_document(conn, doc) → doc_id.

    Step 5 — Insert snippets:
        For each PageContent in pages:
            Build SnippetRecord(
                doc_id     = doc_id,
                page       = page.page,
                text       = page.text,
                table_json = json.dumps(page.tables) if page.tables else None
            )
            Call insert_snippet(conn, snippet)
        Call commit(conn) once after all snippets for this document.

    Step 6 — Record success:
        Add filename to result.ingested.

    Exception handling:
        Wrap Steps 2–6 for each PDF in a try/except.
        On any exception: log to stderr, add (filename, str(exception)) to result.errors.
        Continue to the next file. Never abort the whole run.

    Return result when all PDFs are processed.
    """
```

### Important constraint from store.py review
`insert_document` mutates the passed-in `DocumentRecord` by setting `doc.id`.
Use `doc.id` after calling `insert_document` — do not use `cursor.lastrowid` directly.

---

## `cli.py` — full spec

Two Click commands on a group called `cli`.

```python
import click
from ingest.pipeline import ingest_folder
from ingest.store import get_connection, ensure_schema, list_documents

@click.group()
def cli():
    """Report Extractor — evidence store CLI."""
    pass

@cli.command()
@click.argument("folder", type=click.Path(exists=True, file_okay=False))
@click.option("--db", default="extractor.db", show_default=True,
              help="Path to the SQLite database file.")
def ingest(folder: str, db: str) -> None:
    """Ingest all PDFs in FOLDER into the evidence store."""
    # Call ingest_folder(folder, db)
    # Print one line per file:
    #   [INGEST] ER-Aug25.pdf  (Hindalco / Q1FY26 / earnings_release)  42 pages
    #   [SKIP]   ER-Aug25.pdf  already ingested
    #   [ERROR]  bad.pdf  — <error message>
    # Print summary line:
    #   ---
    #   Ingested: 2  Skipped: 1  Errors: 0

@cli.command(name="list-docs")
@click.option("--db", default="extractor.db", show_default=True,
              help="Path to the SQLite database file.")
def list_docs(db: str) -> None:
    """List all registered documents in the evidence store."""
    # Open the DB (don't call ensure_schema here — read-only intent)
    # Call list_documents(conn)
    # If empty: print "No documents ingested yet."
    # Otherwise print a simple table:
    #   ID  FILENAME         COMPANY    QUARTER   DOC_TYPE            PAGES
    #   1   ER-Aug25.pdf     Hindalco   Q1FY26    earnings_release    42
    #   2   AR-FY26.pdf      Hindalco   FY26      annual_report       460

if __name__ == "__main__":
    cli()
```

---

## Hard constraints
1. `pipeline.py` must import from `ingest.store` and `ingest.parse` — no direct SQL or PDF parsing.
2. `cli.py` must import from `ingest.pipeline` and `ingest.store` — it is a thin wrapper only.
3. `table_json` is `json.dumps(page.tables)` when tables is non-empty; `None` when empty list.
4. Empty parse result (`[]`) goes to `errors`, not `ingested`. Never insert a document with 0 pages.
5. No third-party libraries except `click` (already in spec) and stdlib.
6. Do not add any public functions beyond those specified.

---

## Acceptance tests
Run: `pytest tests/test_ingest_integration.py -v`

The test file is provided and must not be modified.
All tests must pass. Corpus PDFs must be in `docs/` with `.meta.json` sidecars.

Key things the tests verify:
- All 3 docs register with correct metadata and page counts
- Snippet count equals page count for every document
- AR-FY26.pdf produces exactly 460 snippets
- Snippets are sequential (pages 1…N, no gaps)
- No NULL doc_id, page, or text in any snippet row
- "EBITDA" appears in ER-Aug25 snippets
- At least one ER page has structural table_json (≥2×2 table)
- Re-ingest returns all-skipped, no duplicate rows in either table
- Empty folder returns empty IngestResult
- Non-PDF files in folder are ignored
- Corrupt PDF goes to errors, not crash
- Missing sidecar ingests with null metadata (not an error)

---

## Definition of done
`pytest tests/test_ingest_integration.py` exits 0 with all tests passing.
Return a diff of `ingest/pipeline.py` and `ingest/cli.py` only.

import sys
import json
from pathlib import Path
from typing import Optional
import fitz  # pymupdf
import pdfplumber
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
    doc_fitz = None
    doc_plumber = None
    try:
        try:
            doc_fitz = fitz.open(path)
            num_pages_fitz = len(doc_fitz)
        except Exception as e:
            print(f"Warning: Failed to open PDF with PyMuPDF: {e}", file=sys.stderr)
            doc_fitz = None
            num_pages_fitz = 0

        try:
            doc_plumber = pdfplumber.open(path)
            num_pages_plumber = len(doc_plumber.pages)
        except Exception as e:
            print(f"Warning: Failed to open PDF with pdfplumber: {e}", file=sys.stderr)
            doc_plumber = None
            num_pages_plumber = 0

        num_pages = max(num_pages_fitz, num_pages_plumber)
        pages: list[PageContent] = []

        for i in range(num_pages):
            page_num = i + 1
            text = ""
            tables: list[list[list[str]]] = []

            # 1. Text extraction
            if doc_fitz is not None and i < num_pages_fitz:
                try:
                    page_fitz = doc_fitz[i]
                    text = page_fitz.get_text() or ""
                except Exception as e:
                    print(f"Warning: Failed to extract text from page {page_num}: {e}", file=sys.stderr)
                    text = ""

            # 2. Table extraction
            if doc_plumber is not None and i < num_pages_plumber:
                try:
                    page_plumber = doc_plumber.pages[i]
                    raw_tables = page_plumber.extract_tables() or []
                    for table in raw_tables:
                        # Coerce None cells to ""
                        processed_table: list[list[str]] = []
                        for row in table:
                            processed_row = [cell if cell is not None else "" for cell in row]
                            # Filter out empty rows (where every cell is "")
                            if not all(cell == "" for cell in processed_row):
                                processed_table.append(processed_row)
                        # Only include tables with >= 1 row remaining
                        if len(processed_table) > 0:
                            tables.append(processed_table)
                except Exception as e:
                    print(f"Warning: Failed to extract tables from page {page_num}: {e}", file=sys.stderr)
                    tables = []

            pages.append(PageContent(page=page_num, text=text, tables=tables))

        return pages

    finally:
        if doc_fitz is not None:
            try:
                doc_fitz.close()
            except Exception:
                pass
        if doc_plumber is not None:
            try:
                doc_plumber.close()
            except Exception:
                pass


def read_meta(pdf_path: str) -> Optional[dict]:
    """
    Look for a sidecar file at <same directory>/<stem>.meta.json.
    Example: for "/data/docs/ER-Aug25.pdf", look for "/data/docs/ER-Aug25.meta.json"

    Return the parsed dict if the file exists and is valid JSON.
    Return None if the file does not exist.
    Return None if the file exists but contains invalid JSON — log a warning to stderr.
    Do NOT raise.
    """
    meta_path = Path(pdf_path).with_suffix(".meta.json")
    if not meta_path.exists():
        return None
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"Warning: Failed to parse JSON sidecar file at {meta_path}: {e}", file=sys.stderr)
        return None

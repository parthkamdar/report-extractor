import sys
import json
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from ingest.store import (
    get_connection,
    ensure_schema,
    doc_exists,
    insert_document,
    insert_snippet,
    commit,
    DocumentRecord,
    SnippetRecord
)
from ingest.parse import parse_pdf, read_meta

@dataclass
class IngestResult:
    ingested: list[str] = field(default_factory=list)  # filenames newly ingested
    skipped:  list[str] = field(default_factory=list)  # filenames skipped (dedupe)
    errors:   list[tuple[str, str]] = field(default_factory=list)  # (filename, error_msg)

def compute_sha256(path: str) -> str:
    """
    SHA-256 hex digest of the file at path.
    Read in 64KB chunks — safe for large files.
    Return lowercase hex string of length 64.
    """
    sha256_hash = hashlib.sha256()
    with open(path, "rb") as f:
        for byte_block in iter(lambda: f.read(65536), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest().lower()

def ingest_folder(folder: str, db_path: str) -> IngestResult:
    """
    Scan folder for *.pdf files (non-recursive, glob "*.pdf" only).
    Open (or create) the DB at db_path and ensure schema.

    For each PDF found:
    Step 1 — Dedupe
    Step 2 — Read metadata
    Step 3 — Parse
    Step 4 — Register document
    Step 5 — Insert snippets
    Step 6 — Record success
    """
    result = IngestResult()
    folder_path = Path(folder)
    if not folder_path.exists() or not folder_path.is_dir():
        return result

    pdf_paths = sorted(folder_path.glob("*.pdf"))

    conn = get_connection(db_path)
    try:
        ensure_schema(conn)

        for pdf_path in pdf_paths:
            filename = pdf_path.name
            try:
                # Step 1 — Dedupe:
                sha256 = compute_sha256(str(pdf_path))
                if doc_exists(conn, sha256):
                    result.skipped.append(filename)
                    continue

                # Step 2 — Read metadata:
                meta = read_meta(str(pdf_path))

                # Step 3 — Parse:
                pages = parse_pdf(str(pdf_path))
                if not pages:
                    print(f"Warning: parse_pdf returned 0 pages for {filename}", file=sys.stderr)
                    result.errors.append((filename, "parse_pdf returned 0 pages"))
                    continue

                # Step 4 — Register document:
                doc = DocumentRecord(
                    sha256=sha256,
                    path=str(pdf_path.resolve().absolute()),
                    filename=filename,
                    company=meta.get("company") if meta else None,
                    quarter=meta.get("quarter") if meta else None,
                    doc_type=meta.get("doc_type") if meta else None,
                    ingested_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    page_count=len(pages)
                )
                doc_id = insert_document(conn, doc)

                # Step 5 — Insert snippets:
                for page in pages:
                    snippet = SnippetRecord(
                        doc_id=doc_id,
                        page=page.page,
                        text=page.text,
                        table_json=json.dumps(page.tables) if page.tables else None
                      )
                    insert_snippet(conn, snippet)
                commit(conn)

                # Step 6 — Record success:
                result.ingested.append(filename)

            except Exception as e:
                print(f"Error ingesting {filename}: {e}", file=sys.stderr)
                result.errors.append((filename, str(e)))

    finally:
        conn.close()

    return result

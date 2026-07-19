"""
Phase 2 (Retrieval) test fixtures.

ARCHITECT-OWNED. Agents must NEVER modify anything under tests/.
If a fixture here appears wrong (e.g. a signature mismatch with Phase 1
code), the agent halts and writes BLOCKED.md — it does not edit this file.

Session scoping (open thread #8, applied to the new suite only):
the real corpus in docs/ is ingested ONCE per pytest invocation (~2 min)
and the retrieval index is built ONCE (~1-2 min for embeddings).
Phase 1's own test suite and fixtures are untouched by this file.

# VERIFY-SIGNATURE — USER checks these two lines against Phase 1 code
# before launching the runbook:
#   1. ingest.pipeline.ingest_folder(DOCS_DIR, db_path)
#   2. retrieval.index.build_index(db_path)   (this one is defined by
#      the Packet 2A contract, so it is authoritative, not an assumption)
"""

import json
import pathlib

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS_DIR = REPO_ROOT / "docs"
GROUND_TRUTH_PATH = pathlib.Path(__file__).parent / "ground_truth.json"


@pytest.fixture(scope="session")
def corpus_db(tmp_path_factory):
    """Fresh SQLite DB with the real 3-document corpus ingested once."""
    from ingest.pipeline import ingest_folder

    assert DOCS_DIR.is_dir(), f"corpus folder missing: {DOCS_DIR}"
    db_path = tmp_path_factory.mktemp("phase2") / "corpus.db"
    ingest_folder(DOCS_DIR, db_path)  # VERIFY-SIGNATURE
    return db_path


@pytest.fixture(scope="session")
def indexed_db(corpus_db):
    """corpus_db with FTS5 + vector index built (idempotent on re-entry)."""
    from retrieval.index import build_index

    build_index(corpus_db)
    return corpus_db


@pytest.fixture(scope="session")
def ground_truth():
    return json.loads(GROUND_TRUTH_PATH.read_text())

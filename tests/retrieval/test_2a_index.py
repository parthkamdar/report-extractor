"""
Gate 2A — retrieval/index.py acceptance tests.

ARCHITECT-OWNED. Agents must never modify this file.

Contract under test (Packet 2A):
    retrieval.index.build_index(
        db_path, *, rebuild=False,
        embed_model="nomic-embed-text",
        ollama_url="http://localhost:11434",
    ) -> IndexStats

    IndexStats fields (all ints, cumulative counts AFTER the build):
        snippets_total   - rows in ingest's snippets table
        fts_rows         - rows in snippets_fts
        vec_rows         - rows in snippets_vec
        newly_embedded   - snippets embedded during THIS call
        embedding_dim    - dimensionality of stored vectors (must be 768)

Table names `snippets_fts` and `snippets_vec` are part of the contract.
Tests are ordered: the first test performs the initial build.
"""

import sqlite3

from retrieval.index import build_index

# AR-FY26 alone contributes 460 snippets (Phase 1 validated result),
# plus the two earnings releases.
MIN_EXPECTED_SNIPPETS = 460


def test_initial_build_covers_every_snippet(corpus_db):
    stats = build_index(corpus_db)
    assert stats.snippets_total >= MIN_EXPECTED_SNIPPETS
    assert stats.fts_rows == stats.snippets_total
    assert stats.vec_rows == stats.snippets_total
    assert stats.embedding_dim == 768


def test_reindex_is_a_noop(corpus_db):
    before = build_index(corpus_db)
    again = build_index(corpus_db)
    assert again.newly_embedded == 0
    assert again.fts_rows == before.fts_rows
    assert again.vec_rows == before.vec_rows


def test_rebuild_reembeds_everything(corpus_db):
    stats = build_index(corpus_db, rebuild=True)
    assert stats.newly_embedded == stats.snippets_total
    assert stats.fts_rows == stats.snippets_total
    assert stats.vec_rows == stats.snippets_total


def test_fts_finds_known_corpus_terms(corpus_db):
    build_index(corpus_db)
    con = sqlite3.connect(corpus_db)
    try:
        for term in ("EBITDA", "Novelis", "Hindalco", "shipments"):
            (count,) = con.execute(
                "SELECT count(*) FROM snippets_fts WHERE snippets_fts MATCH ?",
                (term,),
            ).fetchone()
            assert count > 0, f"FTS index has no hit for known term {term!r}"
    finally:
        con.close()


def test_index_never_touches_ingest_tables(corpus_db):
    """Row counts in Phase 1's tables are identical before/after a rebuild."""
    con = sqlite3.connect(corpus_db)
    try:
        docs_before = con.execute("SELECT count(*) FROM documents").fetchone()[0]
        snips_before = con.execute("SELECT count(*) FROM snippets").fetchone()[0]
    finally:
        con.close()

    build_index(corpus_db, rebuild=True)

    con = sqlite3.connect(corpus_db)
    try:
        assert con.execute("SELECT count(*) FROM documents").fetchone()[0] == docs_before
        assert con.execute("SELECT count(*) FROM snippets").fetchone()[0] == snips_before
    finally:
        con.close()

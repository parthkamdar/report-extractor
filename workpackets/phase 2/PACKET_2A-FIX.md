# Packet 2A-FIX — FTS index population (external-content no-op bug)

## Defect
`retrieval/index.py`, step 5. For an FTS5 table declared with
`content='snippets'`, all non-MATCH reads (including `SELECT rowid FROM
snippets_fts` and `COUNT(*)`) are delegated to the content table. The
dedupe filter `WHERE id NOT IN (SELECT rowid FROM snippets_fts)`
therefore always excludes every row: the inverted index has never been
populated, while row counts falsely report full coverage. Confirmed by
`test_fts_finds_known_corpus_terms` (MATCH 'EBITDA' → 0).

## Required change — this exact edit and nothing else
In `build_index`, delete the step-5 statement:

```sql
INSERT INTO snippets_fts(rowid, doc_id, page, text, table_json)
SELECT id, doc_id, page, text, table_json FROM snippets
WHERE id NOT IN (SELECT rowid FROM snippets_fts)
```

and replace it with FTS5's rebuild command (idempotent by construction —
it regenerates the index from the content table on every call):

```sql
INSERT INTO snippets_fts(snippets_fts) VALUES('rebuild')
```

followed by the same `conn.commit()`.

## Out of scope
- No changes to any other file, function, or SQL statement.
- No changes to the vector path, stats readback, or CLI.
- tests/, ingest/, docs/, ground truth remain untouchable.
- Do not "improve" the coverage stats to count the shadow index; the
  existing IndexStats semantics stand.

## Gate
`pytest tests/retrieval/ -v` — expectation: the 3 FTS-dependent
failures clear; report the result on the 2 AR ground-truth cases
(ghg_intensity_fy26, novelis_ebitda_per_tonne_fy26_ar) whichever way
they land. If they still fail after this fix, do NOT iterate further —
halt and report top-10 hit dumps (page, score, has_table, first 120
chars) for those two queries via the CLI. Max 2 fix attempts for
anything else, then BLOCKED.md.

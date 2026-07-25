# PACKET-3C-FIX-1 — cover the production `load_page` JOIN path

*Phase 3, Packet 3C, fix 1. Author: architect. One test-fixture correction (architect-owned) + one implementation collapse (agent). Both changes verified by the architect against the real modules before handoff — 34/34 pass on the corrected fixture, and 34/34 still pass with the flat branch deleted.*

## Why

The 3C gate was green but the shipping code path was untested. The delivered `load_page` is dual-path: it sniffs `PRAGMA table_info(snippets)` per call and takes a **flat** branch (`SELECT ... WHERE snippet_id = ?`) or a **JOIN** branch (`snippets s JOIN documents d ... WHERE s.id = ?`). The real store (`ingest/store.py`) has no `snippet_id` column — snippets are keyed on `id`, and `filename` lives on `documents` — so **production always takes the JOIN branch**, and the agent's dual-path was a graceful accommodation of a wrong fixture assumption in my packet, not a defect of its own.

The acceptance fixture hand-rolled a flat `snippets` table with a `snippet_id` column. Every one of the 34 tests therefore exercised only the flat branch. The JOIN branch — the one that runs in 3D against the real store — had zero coverage. A green gate over an untested production path is the exact trap of the last two sessions; this one was mine, seeded by the fixture assumption I flagged as "architect to confirm."

The fix is not "correct the column names." It is: **a fixture must never hand-roll a copy of the production schema.** It builds the fixture DB from the real schema builder so it cannot drift, which collapses `load_page` to the one path that ships.

## Change 1 — corrected acceptance fixture (architect-owned; ships with this packet)

`tests/extract/test_ladder.py` is replaced with the corrected version delivered alongside this packet. The 34 test bodies are byte-unchanged; only the fixture harness changed:

- Added `from ingest.store import ensure_schema`.
- `_db()` now calls `ensure_schema(conn)` (real `documents` + `snippets` tables) with `PRAGMA foreign_keys = ON`, instead of a hand-rolled `_SNIPPETS_DDL`.
- `_put()` now inserts a `documents` row and a `snippets` row (explicit ids; one document per snippet so the store's `UNIQUE(doc_id, page)` never collides on the shared default page). `snippet_id` in the tests is `snippets.id`; page text goes in `snippets.text`, page number in `snippets.page`.

Test **count is unchanged at 34** — no functions added or removed, so there is no count to re-derive. Do not re-author this file; install it verbatim, exactly as with the original §7 suite.

## Change 2 — collapse `load_page` to the single JOIN path (agent)

Delete the `PRAGMA table_info` sniff and the flat branch. Replace the whole `load_page` function in `extract/ladder.py` with exactly this (verified by the architect to pass all 34 corrected tests, and to be the only path the real schema uses):

```python
def load_page(conn: sqlite3.Connection, snippet_id: int) -> PagePayload:
    """Read-only. Reconstruct the full page payload from the store by snippet id
    (snippets.id). Joins documents for the filename. Raises KeyError if absent."""
    cursor = conn.cursor()
    cursor.execute(
        "SELECT s.text, d.filename, s.page, s.table_json "
        "FROM snippets s JOIN documents d ON s.doc_id = d.id "
        "WHERE s.id = ?",
        (snippet_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise KeyError(f"Snippet ID {snippet_id} not found in store.")
    return PagePayload(
        page_text=row[0], filename=row[1], page_number=row[2], table_json=row[3],
    )
```

Nothing else in `ladder.py` changes. The per-call `PRAGMA` and the flat `SELECT` disappear entirely; there is now one query, and it is the one under test.

## Constraints (unchanged)

Do not touch `verify.py`, `extract.py`, `retrieval/`, `ingest/`, ground truth, or any other test file. This packet's only code change is the `load_page` body above; its only test change is the fixture, which ships pre-written.

## Delivery & evidence (Decision 35)

Scope the agent's run to this packet's file only:

```
PYTHONPATH=. <venv>/bin/pytest tests/extract/test_ladder.py
```

Report pastes: that scoped run (expect `34 passed`), `git status --porcelain`, `git diff` attached as a file, and the sacred-file hashes for the **six** pinned test files plus `tests/retrieval/ground_truth.json` — named explicitly this time:

```
tests/extract/test_verify.py           (Method A)
tests/extract/test_verify_corpus.py    (Method A)
tests/extract/conftest.py              (Method A)
tests/extract/test_verify_fix1.py      (Method A)
tests/extract/test_verify_fix2.py      (Method A)
tests/extract/test_extract.py          (Method A)
tests/retrieval/ground_truth.json      (Method B)
```

Do **not** run the full/ingest suite inside the agent session (it crashes the machine). Full-suite verification is the user's, from a clean terminal after the session closes.

## Re-pin after delivery

`tests/extract/test_ladder.py` becomes a sacred file. Its Method-A pin is computed from the file as it lands in the repo (Decision 30), by the architect, after the agent confirms it is installed verbatim. Architect's pre-handoff Method-A preview of the corrected file (informational, not the binding pin): `c42d6c3c28e75c4bcac1e71a9f30adfcceb644a84eefc17a067ff9a731c288ee`.

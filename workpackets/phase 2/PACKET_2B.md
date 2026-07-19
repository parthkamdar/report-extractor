# Packet 2B — Fused search (keyword + vector + table priority)

## Objective
Add `retrieval/search.py`: keyword search, vector search, and a fused
`search()` that merges them with Reciprocal Rank Fusion plus a constant
bonus for table-bearing pages, so that a table page and a narrative
restatement matching the same query always order table-first
(Decision 14 — the $1,756 lesson).

## Files
```
retrieval/search.py     # new
retrieval/cli.py        # extend: `search "<query>" [--doc FILENAME] [-k N]`
```

## Interface contract (exact)
```python
# retrieval/search.py
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class SearchHit:
    snippet_id: int
    document_id: int
    filename: str        # document filename as stored by ingest
    page_number: int     # 1-based
    score: float
    has_table: bool      # snippet's table_json is non-empty (see below)
    text: str            # full snippet text

RRF_K = 60
TABLE_BONUS = 1.0 / RRF_K   # equivalent to a rank-0 vote from a third voter

def expand_query(query: str) -> list[str]: ...
def keyword_search(db_path: Path, query: str, k: int = 50) -> list[SearchHit]: ...
def vector_search(
    db_path: Path, query: str, k: int = 50,
    embed_model: str = "nomic-embed-text",
    ollama_url: str = "http://localhost:11434",
) -> list[SearchHit]: ...
def search(
    db_path: Path, query: str, *, k: int = 10, document: str | None = None,
) -> list[SearchHit]: ...
```

## Required behaviour
1. **`expand_query`**: lowercase; strip all punctuation to whitespace
   (queries contain `/`, `(`, `)` — these must never reach FTS5 raw);
   split to terms; drop empty terms; append unit variants from a
   module-level dict `VARIANTS = {"ton": "tonne", "tonne": "ton",
   "tons": "tonnes", "tonnes": "tons"}` (both directions, no
   duplicates, original order preserved, variants appended at the end).
   This is a stopgap — the real label map is Phase 4; do not build more.
2. **`keyword_search`**: FTS5 `MATCH` over the expanded terms joined
   with `OR`, ranked by bm25. Scores in `SearchHit.score` must be
   descending-better (negate bm25 if needed).
3. **`vector_search`**: embed the raw query string via Ollama, k-NN
   against `snippets_vec`, distance converted so higher score = better.
4. **`search` (fusion)**: take top-50 candidates from each of keyword
   and vector search;
   `score(s) = Σ_voters 1/(RRF_K + rank_voter(s)) + (TABLE_BONUS if s.has_table else 0)`
   with rank starting at 0 within each voter's list. Sort by score
   descending, ties broken by ascending `snippet_id` (full determinism —
   identical calls return identical lists). Return top `k`.
5. **`document` filter**: when given, restrict BOTH candidate searches
   to snippets of that document (filter before ranking, so the caller
   still gets k in-document candidates, not the survivors of a global
   top-50).
6. **`has_table`**: True iff the snippet's `table_json` column is
   non-empty — treat `NULL`, `""`, `"[]"`, and `"null"` all as empty.
7. CLI `search` prints rank, filename, page, score, a `[TABLE]` marker,
   and the first ~200 chars of text.

## Constraints
Same as Packet 2A: never touch `ingest/`, `tests/`, `docs/`, ground
truth; local-only HTTP; plain Python; no frameworks. Read-only access
to Phase 1 tables.

## Acceptance
`pytest tests/retrieval/test_2a_index.py tests/retrieval/test_2b_search.py`
fully green on the target machine. 2B's tests pin: ranked results,
determinism, doc filtering, punctuation-safe queries, ton↔tonne
cross-document retrieval, table-over-narrative ordering for the
$1,756 and $544 cases, and trap queries not crashing.

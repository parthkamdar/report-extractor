# Packet 2A — Retrieval index builder

## Objective
Create a new `retrieval/` package with an explicit, idempotent index-build
step that adds FTS5 keyword and vector search structures to the existing
Phase 1 SQLite database — without touching the `ingest/` package or its
tables in any way.

## Files to create
```
retrieval/__init__.py
retrieval/index.py      # all DDL/DML for the two new virtual tables lives here
retrieval/cli.py        # click CLI: `python -m retrieval.cli index <db_path>`
```

## Interface contract (exact)
```python
# retrieval/index.py
from dataclasses import dataclass
from pathlib import Path

@dataclass
class IndexStats:
    snippets_total: int    # rows in ingest's snippets table
    fts_rows: int          # rows in snippets_fts AFTER this call
    vec_rows: int          # rows in snippets_vec AFTER this call
    newly_embedded: int    # snippets embedded during THIS call
    embedding_dim: int     # dimensionality of stored vectors (768)

def build_index(
    db_path: Path,
    *,
    rebuild: bool = False,
    embed_model: str = "nomic-embed-text",
    ollama_url: str = "http://localhost:11434",
    batch_size: int = 32,
) -> IndexStats: ...
```

## Required behaviour
1. **FTS5**: virtual table named exactly `snippets_fts`, external-content
   over `snippets(text)` keyed by the snippet primary key, `unicode61`
   tokenizer with `remove_diacritics 2`. Read the actual `snippets`
   schema from `ingest/store.py` — do not guess column names.
2. **Vectors**: sqlite-vec `vec0` virtual table named exactly
   `snippets_vec`, one row per snippet, keyed by snippet id, 768-dim
   float embeddings from `nomic-embed-text` via the local Ollama HTTP
   API (`requests`, batched, `batch_size` per call). Embed the snippet's
   full text truncated to the first 8,000 characters.
3. **Idempotent**: a repeat call embeds only snippets not yet present in
   `snippets_vec` and brings `snippets_fts` to full coverage without
   duplicating rows. Second consecutive call ⇒ `newly_embedded == 0`.
4. **`rebuild=True`**: drop and fully recreate both virtual tables;
   `newly_embedded == snippets_total` afterwards.
5. **Fail loud**: if Ollama is unreachable, the model is missing, or
   sqlite-vec cannot load, raise with a clear message. No silent partial
   indexes. (Partial progress already committed may remain — the next
   run resumes; that is what idempotency is for.)
6. `IndexStats` counts are read back from the database after the build,
   not inferred from loop counters.
7. CLI `index` command prints the stats fields and supports `--rebuild`.

## Constraints (inviolable)
- Never modify anything under `ingest/`, `tests/`, `docs/`, or the
  ground truth. Never issue DDL/DML against Phase 1's `documents` /
  `snippets` tables.
- Local only: HTTP calls go to `ollama_url` and nowhere else.
- Plain Python + click + requests + sqlite3 + sqlite-vec. No agent
  frameworks, no ORM.
- Deterministic, debuggable, typed signatures as above.

## Acceptance
`pytest tests/retrieval/test_2a_index.py` fully green on the target
machine. The tests define coverage, idempotency, rebuild semantics,
FTS sanity on known corpus terms, and ingest-table immutability.

# Phase 2 Runbook — Retrieval (autonomous, Decision 19)

Execute packets strictly in sequence. A packet is complete only when its
gate command exits green on this machine. Do not begin the next packet
before the current gate passes.

## Step 0 — Pre-flight (before any code)
Verify, in order; on any failure write BLOCKED.md and halt:
1. `python -c "import sqlite_vec"` succeeds.
2. `curl -s http://localhost:11434/api/tags` lists `nomic-embed-text`.
3. `docs/` contains ER-Aug25.pdf, ER-May26.pdf, AR-FY26.pdf with their
   `.meta.json` sidecars.
4. `tests/retrieval/` contains conftest.py, ground_truth.json, and the
   three test files.
5. Read `ingest/store.py` to learn the real snippets/documents schema
   before writing any SQL.

## Sequence
| Step | Packet | Gate command |
|------|--------|--------------|
| 1 | PACKET_2A.md | `pytest tests/retrieval/test_2a_index.py -v` |
| 2 | PACKET_2B.md | `pytest tests/retrieval/test_2a_index.py tests/retrieval/test_2b_search.py -v` |
| 3 | PACKET_2C.md | `pytest tests/retrieval/ -v` then `pytest tests/ -v` (full repo, ~30 min — run once, at the very end) |

Note: every pytest invocation re-ingests the corpus and re-embeds once
(session fixtures, ~3–4 min startup). This is expected; do not "optimize"
it.

## Fix policy
- Maximum **5 fix attempts per gate**. An attempt = one edit-and-rerun
  cycle. On the 5th failure, write `BLOCKED.md` (failing tests, attempts
  made, current hypothesis, relevant tracebacks) and halt the run.
- Fix the implementation, never the expectation.

## Inviolable rules (from .agents/rules, restated)
1. Never modify anything under `tests/`, `docs/`, ground truth files,
   or the `ingest/` package. If a fixture in `tests/retrieval/conftest.py`
   appears incompatible with Phase 1 code, that is a BLOCKED.md, not an
   edit.
2. All new SQL lives in `retrieval/index.py` (DDL for the two virtual
   tables) and `retrieval/search.py` (read-only queries). Nothing else
   touches the database.
3. Local only: the only network endpoint is the local Ollama API.
4. No agent frameworks, no ORM, no clever indirection. Plain Python.
5. No special-casing of ground-truth question ids or expected values
   anywhere in `retrieval/`.

## Done means
`pytest tests/` fully green, BLOCKED.md absent, `git status` shows new
files only under `retrieval/` (plus nothing modified elsewhere).

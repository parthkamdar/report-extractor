# Report Extractor & Analyser — rules for Claude Code

Local-first tool extracting bespoke financial metrics from Indian listed-company
PDFs with full provenance. Read `docs-project/PROJECT_STATE.md`,
`docs-project/DECISIONS.md`, and `docs-project/PHASE_PLAN.md` at the start of
every session before writing any code.

## Inviolable principles (never compromise, never relitigate)
1. The LLM locates; deterministic code decides whether to trust it. No model
   output survives without tracing to verbatim printed text via the verify gate.
2. Flag, don't fabricate. Every output cell is exactly one of: sourced (with
   provenance), derived (Python-computed from sourced inputs, labelled), or
   flagged "not found — manual check". No estimates, ever.
3. All arithmetic in Python, never in the model. Extraction calls: temp 0,
   thinking off, JSON-schema-enforced.
4. Local & free only: Ollama models, OSS tooling, no paid APIs in the pipeline.
5. No agent frameworks inside the pipeline. Plain, debuggable Python.

## Hard boundaries
- NEVER modify anything under `tests/` or any `ground_truth.json` unless the
  task explicitly says "amend acceptance tests" and quotes the human's approval.
  Tests define done; implementation bends to tests, never the reverse.
- `ingest/` is sealed (Phase 1 complete, 69/69). Changes there require explicit
  human approval in the task prompt.
- No special-casing of ground-truth ids, pages, or values anywhere in pipeline
  code.
- Work in small, reviewable increments. Run the relevant pytest gate after
  every change; paste results before claiming completion. Never claim tests
  pass without having run them in this session.

## Environment
- Python venv: `.venv/bin/python` (Python 3.14). Test runner:
  `.venv/bin/python -m pytest tests/retrieval/ -v` (fast, ~3 min) and
  `.venv/bin/python -m pytest tests/ -v` (full, ~26 min — run only as a final
  gate, never during iteration).
- Ollama at localhost:11434 (gemma 26B, qwen3.6:27b, nomic-embed-text).
  SQLite + sqlite-vec for all state. Corpus in `docs/` (3 PDFs + sidecars).
- Scratch diagnostics live at repo root (diag_*.py, diag.db) — fine to read,
  don't commit as pipeline code.

## Current status pointer
See PROJECT_STATE.md "Where we are". Update the three memory docs is NOT your
job — the human maintains them with the architect chat at session closeout.

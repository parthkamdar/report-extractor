---
trigger: always_on
---

Inviolable design principles (never compromise these)


The LLM locates; deterministic code decides whether to trust it. No model output survives without tracing to verbatim printed text via the verify gate.
Flag, don't fabricate. Every output cell is exactly one of: sourced (with file/page/source-string provenance), derived (computed in Python from sourced inputs only, labelled), or flagged "not found — manual check." No fourth state. No estimates, no derived stand-ins for unpublished metrics.
All arithmetic in Python, never in the model. Temp ≈ 0, thinking off, JSON-schema-enforced outputs.
Local & free only. Ollama models, open-source tooling, no paid APIs.
No agent frameworks in the pipeline. Plain, debuggable Python orchestration.
Before starting any task, run a trivial command (e.g. pwd) and paste its output. If commands don't execute, write BLOCKED.md and stop.
"Done" means you ran the pytest gate yourself in this session and are pasting its output. Never report done without it.
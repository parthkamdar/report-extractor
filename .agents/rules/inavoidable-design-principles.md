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
Never modify anything under tests/, and never touch tests/retrieval/ground_truth.json. Tests and ground truth are architect-owned. If a test seems wrong, write it up in BLOCKED.md and stop — do not "fix" the test.
ingest/ and retrieval/ are sealed. Read them freely; never edit them.
Work only within the file layout the current packet specifies. After 5 failed fix attempts on a gate, write BLOCKED.md with the evidence and stop.
 "Any change outside the packet's file layout — including environment, config, or deletions — is a deviation and must be reported, even if it was needed to run the gates."
 Never modify any file, artifact, or data that a verification script or test checks in order to make the check pass. If a gate fails and you believe the gate itself is wrong, halt, write the evidence to BLOCKED.md, and stop. Only the architect changes gates.

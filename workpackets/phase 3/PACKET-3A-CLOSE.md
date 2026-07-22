# PACKET 3A-CLOSE — mechanical closeout (git repair + cleanup + page dumps)

**Phase 3. No code changes in this packet. Exact commands only — do not improvise,
do not "improve" anything. All agent rules in `.agents/rules/` apply, including:
any action outside this packet's command list is a deviation and must be reported.**

## 0. Gate-proof (mandatory first step)
Run `pwd` and `git --version`. Paste observed output at the top of your report.
If commands do not execute, write BLOCKED.md and stop.

## 1. Context
Packet 3A's code (`extract/verify.py`) is already reviewed and accepted by the
architect. This packet only: (a) repairs the git baseline, which was found to
predate Phase 2's final state, (b) finishes workspace cleanup, (c) produces
three page dumps the architect needs for corpus tests. A verification script
(`verify_3a_close.sh`, architect-owned, read-only) will judge the result.

## 2. Sealed / forbidden
- Never edit any file under `ingest/`, `retrieval/`, `tests/`, or `.agents/`.
  You will COMMIT some of these files (committing is not editing).
- Never edit `extract/verify.py` — it is reviewed and frozen for this packet.
- Never run `git push`, `git rebase`, `git reset`, or delete any commit.
- `verify_3a_close.sh` and `tests/extract/test_verify.py` are read-only.

## 3. Commands (run in exactly this order)

### 3.1 .gitignore + untrack pycache
```bash
cat >> .gitignore <<'EOF'
__pycache__/
*.pyc
.venv/
diag.db
*.diff
page_*_dump.txt
verify_3a_close.sh
EOF
git rm -r --cached ingest/__pycache__ retrieval/__pycache__ 2>/dev/null || true
```

### 3.2 Move root diagnostic stragglers
```bash
mv diag_ar_misses.py diag_value_pages.py diag_ghg_rank.py diagnostics/ 2>/dev/null || true
```

### 3.3 Root ground_truth.json — conditional, evidence in report
```bash
cmp -s ground_truth.json tests/retrieval/ground_truth.json && echo IDENTICAL || echo DIFFERENT
```
- If it printed `IDENTICAL`: run `rm ground_truth.json` (it is a stale duplicate;
  the canonical file is `tests/retrieval/ground_truth.json`).
- If it printed `DIFFERENT`: do NOT delete or modify anything. Run
  `diff ground_truth.json tests/retrieval/ground_truth.json` and paste the full
  output in your report. The architect decides (Decision 22: ground truth is
  architect-only).
- Paste whichever outputs you observed.

### 3.4 Commit 1 — Phase 2 true final state
```bash
git add .gitignore retrieval/search.py ingest/pipeline.py .agents/rules/ spike1.py "workpackets/phase 2/" diagnostics/
git commit -m "phase-2 true final state: 4-voter fusion + champion promotion, utcnow fix, agent rules, phase-2 artifacts"
```

### 3.5 Commit 2 — Packet 3A
```bash
git add extract/ tests/extract/ "workpackets/phase 3/"
git commit -m "packet 3A: cell-context verify gate (extract/verify.py) + architect test suite, 36/36"
```
If `git status --porcelain` still shows anything other than untracked
`packet3a.diff`, `extractor.db`, `page_*_dump.txt`, or `verify_3a_close.sh`
after both commits, paste it in the report — do not commit extras on your own.

### 3.6 Page dumps for the architect
```bash
PYTHONPATH=. .venv/bin/python - <<'EOF'
import sqlite3
DB = "extractor.db"
AR_DOC_ID = 1
con = sqlite3.connect(DB)
for page in (44, 45, 282):
    rows = con.execute(
        "SELECT id, text, table_json FROM snippets WHERE doc_id=? AND page=?",
        (AR_DOC_ID, page)).fetchall()
    with open(f"page_{page}_dump.txt", "w") as f:
        for sid, text, tj in rows:
            f.write(f"=== snippet {sid} ===\n--- TEXT ---\n{text}\n--- TABLE_JSON ---\n{tj}\n\n")
    print(f"page_{page}_dump.txt: {len(rows)} snippet(s)")
EOF
```
Each of the three lines must report >= 1 snippet. If any reports 0, stop and
put the observed output in BLOCKED.md — do not change the query to "make it work".

### 3.7 Verification
```bash
bash verify_3a_close.sh
```

## 4. Acceptance gate
`verify_3a_close.sh` prints no `FAIL` lines (a `DIFFERS — kept for architect`
result on check 8 counts as pass only if section 3.3's diff output is in your
report).

## 5. Report format
1. Gate-proof output (section 0).
2. Output of section 3.3 (IDENTICAL/DIFFERENT + diff if different).
3. `git log --oneline -5` output.
4. Section 3.6 output (the three snippet counts).
5. Full `verify_3a_close.sh` output, verbatim.
6. Deviations: every command you ran that is not listed above, or "none".

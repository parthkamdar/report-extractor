#!/bin/bash
# ER page dumps for 3A-FIX-1 adapter/table-mode design. Run from repo root.
PYTHONPATH=. .venv/bin/python - <<'PYEOF'
import sqlite3
con = sqlite3.connect("extractor.db")
for doc_id, fname, pages in [(2, "ER-Aug25", range(1, 6)), (3, "ER-May26", range(1, 7))]:
    with open(f"er_{fname}_dump.txt", "w") as f:
        for page in pages:
            for sid, text, tj in con.execute(
                "SELECT id, text, table_json FROM snippets WHERE doc_id=? AND page=?",
                (doc_id, page)):
                f.write(f"=== doc {doc_id} page {page} snippet {sid} ===\n--- TEXT ---\n{text}\n--- TABLE_JSON ---\n{tj}\n\n")
    print(f"er_{fname}_dump.txt written")
PYEOF

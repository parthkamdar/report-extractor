from pathlib import Path
from retrieval.search import search, keyword_search, vector_search

DB = Path("diag.db")
Q = "Aluminium-specific GHG intensity FY26 (full year)"

fused = search(DB, Q, k=50, document="AR-FY26.pdf")
kw = keyword_search(DB, Q, k=200, document="AR-FY26.pdf")
vec = vector_search(DB, Q, k=200, document="AR-FY26.pdf")

for name, hits in (("FUSED", fused), ("KEYWORD", kw), ("VECTOR", vec)):
    ranks = {h.page_number: i for i, h in enumerate(hits) if h.page_number in (45, 282)}
    print(f"{name:7s} p45 -> {ranks.get(45, 'not in list')}   p282 -> {ranks.get(282, 'not in list')}")
print("FUSED top-15:", [(i, h.page_number, "T" if h.has_table else "-") for i, h in enumerate(fused[:15])])
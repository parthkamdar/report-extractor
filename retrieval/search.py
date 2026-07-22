import re
import struct
import sqlite3
from dataclasses import dataclass
from pathlib import Path
import requests
from retrieval.windows import best_window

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
TABLE_BOOST = 1.15   # multiplicative: table pages win against comparable
                     # narrative pages, but cannot leapfrog far more
                     # relevant ones (Decision 14, rescaled for large docs)
CANDIDATES_K = 200   # per-voter candidate pull depth for fusion

VARIANTS = {
    "ton": "tonne",
    "tonne": "ton",
    "tons": "tonnes",
    "tonnes": "tons"
}


def serialize_float32(vector: list[float]) -> bytes:
    """Pack list of floats into a binary float32 blob."""
    return struct.pack(f"{len(vector)}f", *vector)


def _load_extensions(conn: sqlite3.Connection) -> None:
    """Safely load sqlite-vec extension and disable extension loading afterwards."""
    try:
        import sqlite_vec
    except ImportError as e:
        raise RuntimeError("The 'sqlite-vec' python package is not installed.") from e

    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
    except Exception as e:
        raise RuntimeError("Failed to load 'sqlite-vec' SQLite extension.") from e


def expand_query(query: str) -> list[str]:
    """
    Sanitize query: lowercase, strip all punctuation to whitespace,
    split to terms, drop empty terms, and append unit variants at the end.
    """
    cleaned = re.sub(r"[^\w\s]", " ", query.lower())
    original_terms = [t for t in cleaned.split() if t]
    
    seen = set(original_terms)
    appends = []
    for t in original_terms:
        if t in VARIANTS:
            var = VARIANTS[t]
            if var not in seen:
                seen.add(var)
                appends.append(var)
                
    return original_terms + appends


def _norm(s: str) -> str:
    """Lowercase, punctuation->space, collapsed whitespace (phrase matching)."""
    return " ".join(re.sub(r"[^\w\s]", " ", s.lower()).split())


def _bigrams(query: str) -> list[str]:
    """Consecutive word pairs of the sanitized query (no unit variants)."""
    t = [x for x in _norm(query).split() if x]
    return [f"{a} {b}" for a, b in zip(t, t[1:])]


def keyword_search(
    db_path: Path,
    query: str,
    k: int = 50,
    *,
    document: str | None = None,
) -> list[SearchHit]:
    """Execute FTS5 MATCH over expanded query terms."""
    expanded_terms = expand_query(query)
    if not expanded_terms:
        return []

    # Join with OR
    fts_query = " OR ".join(expanded_terms)

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    _load_extensions(conn)

    try:
        query_str = """
            SELECT 
                s.id AS snippet_id,
                s.doc_id AS document_id,
                d.filename AS filename,
                s.page AS page_number,
                bm25(snippets_fts) AS bm25_score,
                s.table_json AS table_json,
                s.text AS text
            FROM snippets_fts fts
            JOIN snippets s ON s.id = fts.rowid
            JOIN documents d ON d.id = s.doc_id
            WHERE snippets_fts MATCH ?
        """
        params = [fts_query]
        if document is not None:
            query_str += " AND d.filename = ?"
            params.append(document)

        query_str += " ORDER BY bm25_score ASC LIMIT ?"
        params.append(k)

        cursor = conn.cursor()
        cursor.execute(query_str, params)
        rows = cursor.fetchall()

        hits = []
        for row in rows:
            s_id, doc_id, filename, page, bm25_score, table_json, text = row
            has_table = bool(table_json and table_json not in ("", "[]", "null"))
            # Negate bm25 score so higher score = better
            score = -bm25_score
            hits.append(SearchHit(
                snippet_id=s_id,
                document_id=doc_id,
                filename=filename,
                page_number=page,
                score=score,
                has_table=has_table,
                text=text
            ))
        return hits
    finally:
        conn.close()


def vector_search(
    db_path: Path,
    query: str,
    k: int = 50,
    embed_model: str = "nomic-embed-text",
    ollama_url: str = "http://localhost:11434",
    *,
    document: str | None = None,
) -> list[SearchHit]:
    """Execute k-NN query over sqlite-vec using Ollama embedding."""
    # 1. Generate query embedding from Ollama
    try:
        resp = requests.post(
            f"{ollama_url}/api/embed",
            json={"model": embed_model, "input": [query]},
            timeout=15
        )
        resp.raise_for_status()
        query_vec = resp.json()["embeddings"][0]
    except requests.RequestException as e:
        raise RuntimeError(f"Ollama query embedding request failed: {e}") from e

    serialized_vec = serialize_float32(query_vec)

    # 2. Query sqlite-vec table
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    _load_extensions(conn)

    try:
        if document is not None:
            query_str = """
                SELECT 
                    sv.id AS snippet_id,
                    sv.distance AS distance,
                    s.doc_id AS document_id,
                    d.filename AS filename,
                    s.page AS page_number,
                    s.table_json AS table_json,
                    s.text AS text
                FROM snippets_vec sv
                JOIN snippets s ON s.id = sv.id
                JOIN documents d ON d.id = s.doc_id
                WHERE sv.id IN (
                    SELECT sn.id FROM snippets sn 
                    JOIN documents doc ON doc.id = sn.doc_id 
                    WHERE doc.filename = ?
                )
                  AND sv.embedding MATCH ?
                  AND k = ?
                ORDER BY sv.distance ASC
            """
            params = [document, serialized_vec, k]
        else:
            query_str = """
                SELECT 
                    sv.id AS snippet_id,
                    sv.distance AS distance,
                    s.doc_id AS document_id,
                    d.filename AS filename,
                    s.page AS page_number,
                    s.table_json AS table_json,
                    s.text AS text
                FROM snippets_vec sv
                JOIN snippets s ON s.id = sv.id
                JOIN documents d ON d.id = s.doc_id
                WHERE sv.embedding MATCH ?
                  AND k = ?
                ORDER BY sv.distance ASC
            """
            params = [serialized_vec, k]

        cursor = conn.cursor()
        cursor.execute(query_str, params)
        rows = cursor.fetchall()

        hits = []
        for row in rows:
            s_id, distance, doc_id, filename, page, table_json, text = row
            has_table = bool(table_json and table_json not in ("", "[]", "null"))
            # Distance converted: higher score = better
            score = 1.0 / (1.0 + distance)
            hits.append(SearchHit(
                snippet_id=s_id,
                document_id=doc_id,
                filename=filename,
                page_number=page,
                score=score,
                has_table=has_table,
                text=text
            ))
        return hits
    finally:
        conn.close()


def search(
    db_path: Path,
    query: str,
    *,
    k: int = 10,
    document: str | None = None,
) -> list[SearchHit]:
    """RRF over four voters (FTS5 keyword, vector, window term-density,
    phrase-bigram evidence) with multiplicative table boost, plus champion
    promotion: each voter's rank-0 page is guaranteed a top-k slot, filled
    from the tail so the RRF head order is preserved. Deterministic."""
    kw_hits = keyword_search(db_path, query, k=CANDIDATES_K, document=document)
    vec_hits = vector_search(db_path, query, k=CANDIDATES_K, document=document)
    terms = expand_query(query)
    unique_terms = list(dict.fromkeys(terms))
    bigrams = _bigrams(query)

    candidates: dict[int, SearchHit] = {}
    kw_ranks: dict[int, int] = {}
    for rank, hit in enumerate(kw_hits):
        candidates[hit.snippet_id] = hit
        kw_ranks[hit.snippet_id] = rank

    vec_ranks: dict[int, int] = {}
    for rank, hit in enumerate(vec_hits):
        if hit.snippet_id not in candidates:
            candidates[hit.snippet_id] = hit
        vec_ranks[hit.snippet_id] = rank

    def _win_key(hit: SearchHit) -> tuple[int, int, int]:
        win = best_window(hit.text, unique_terms).lower()
        coverage = sum(1 for t in unique_terms if t in win)
        occurrences = sum(win.count(t) for t in unique_terms)
        return (coverage, occurrences, -hit.snippet_id)

    def _phrase_key(hit: SearchHit) -> tuple[int, int, int]:
        nt = _norm(hit.text)
        coverage = sum(1 for b in bigrams if b in nt)
        occurrences = sum(nt.count(b) for b in bigrams)
        return (coverage, occurrences, -hit.snippet_id)

    win_sorted = sorted(candidates.values(), key=_win_key, reverse=True)
    phr_sorted = sorted(candidates.values(), key=_phrase_key, reverse=True)
    win_ranks = {h.snippet_id: r for r, h in enumerate(win_sorted)}
    phr_ranks = {h.snippet_id: r for r, h in enumerate(phr_sorted)}

    scored: list[tuple[SearchHit, float]] = []
    for s_id, hit in candidates.items():
        score = 0.0
        for ranks in (kw_ranks, vec_ranks, win_ranks, phr_ranks):
            if s_id in ranks:
                score += 1.0 / (RRF_K + ranks[s_id])
        if hit.has_table:
            score *= TABLE_BOOST
        scored.append((hit, score))

    scored.sort(key=lambda x: (-x[1], x[0].snippet_id))
    fused = [
        SearchHit(
            snippet_id=h.snippet_id,
            document_id=h.document_id,
            filename=h.filename,
            page_number=h.page_number,
            score=score,
            has_table=h.has_table,
            text=h.text,
        )
        for h, score in scored
    ]

    # Champion promotion. Fixed voter order for determinism:
    # phrase, window, keyword, vector.
    champions: list[SearchHit] = []
    for lst in (phr_sorted, win_sorted, kw_hits, vec_hits):
        if lst:
            c = lst[0]
            if all(c.snippet_id != x.snippet_id for x in champions):
                champions.append(c)

    top = fused[:k]
    present = {h.snippet_id for h in top}
    to_add = [c for c in champions if c.snippet_id not in present][:k]
    if to_add:
        top = top[: max(0, k - len(to_add))] + to_add
    return top

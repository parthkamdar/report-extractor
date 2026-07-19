import struct
import sqlite3
from dataclasses import dataclass
from pathlib import Path
import requests

@dataclass
class IndexStats:
    snippets_total: int    # rows in ingest's snippets table
    fts_rows: int          # rows in snippets_fts AFTER this call
    vec_rows: int          # rows in snippets_vec AFTER this call
    newly_embedded: int    # snippets embedded during THIS call
    embedding_dim: int     # dimensionality of stored vectors (768)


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


def build_index(
    db_path: Path,
    *,
    rebuild: bool = False,
    embed_model: str = "nomic-embed-text",
    ollama_url: str = "http://localhost:11434",
    batch_size: int = 32,
) -> IndexStats:
    # 1. Verify Ollama is running and has the model
    try:
        resp = requests.get(f"{ollama_url}/api/tags", timeout=5)
        resp.raise_for_status()
        tags_data = resp.json()
        models = [m["name"] for m in tags_data.get("models", [])]
        
        # Check if the requested model (or model with :latest tag) exists
        model_found = False
        for m in models:
            if m == embed_model or m.startswith(embed_model + ":"):
                model_found = True
                break
        if not model_found:
            raise RuntimeError(f"Ollama does not have model '{embed_model}'. Found: {models}")
    except requests.RequestException as e:
        raise RuntimeError(f"Failed to reach Ollama at {ollama_url}") from e

    # 2. Connect to the database and load extension
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    _load_extensions(conn)

    try:
        # 3. Handle rebuild
        if rebuild:
            conn.execute("DROP TABLE IF EXISTS snippets_fts")
            conn.execute("DROP TABLE IF EXISTS snippets_vec")
            conn.commit()

        # 4. Create virtual tables
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS snippets_fts USING fts5(
                doc_id UNINDEXED,
                page UNINDEXED,
                text,
                table_json UNINDEXED,
                content='snippets',
                content_rowid='id',
                tokenize="unicode61 remove_diacritics 2"
            )
        """)
        conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS snippets_vec USING vec0(
                id INTEGER PRIMARY KEY,
                embedding float[768]
            )
        """)
        conn.commit()

        # 5. Populate FTS5 table idempotently
        conn.execute("INSERT INTO snippets_fts(snippets_fts) VALUES('rebuild')")
        conn.commit()

        # 6. Fetch snippets that need vector embedding
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, text FROM snippets
            WHERE id NOT IN (SELECT id FROM snippets_vec)
            ORDER BY id ASC
        """)
        missing = cursor.fetchall()

        newly_embedded = 0
        if missing:
            for i in range(0, len(missing), batch_size):
                batch = missing[i : i + batch_size]
                batch_ids = [row[0] for row in batch]
                # Truncate texts to 8,000 characters
                batch_texts = [row[1][:8000] for row in batch]

                try:
                    embed_resp = requests.post(
                        f"{ollama_url}/api/embed",
                        json={"model": embed_model, "input": batch_texts},
                        timeout=30
                    )
                    embed_resp.raise_for_status()
                    embed_data = embed_resp.json()
                    embeddings = embed_data.get("embeddings", [])
                    if len(embeddings) != len(batch):
                        raise RuntimeError(
                            f"Expected {len(batch)} embeddings, got {len(embeddings)}"
                        )
                except requests.RequestException as e:
                    raise RuntimeError(f"Ollama embedding generation failed: {e}") from e

                # Insert vector records
                for s_id, emb in zip(batch_ids, embeddings):
                    serialized_emb = serialize_float32(emb)
                    conn.execute(
                        "INSERT INTO snippets_vec(id, embedding) VALUES (?, ?)",
                        (s_id, serialized_emb)
                    )
                conn.commit()
                newly_embedded += len(batch)

        # 7. Read stats back from database
        snippets_total = conn.execute("SELECT COUNT(*) FROM snippets").fetchone()[0]
        fts_rows = conn.execute("SELECT COUNT(*) FROM snippets_fts").fetchone()[0]
        vec_rows = conn.execute("SELECT COUNT(*) FROM snippets_vec").fetchone()[0]
        
        # Determine dimension from the DB if any rows exist, otherwise default to 768
        dim_row = conn.execute(
            "SELECT vec_length(embedding) FROM snippets_vec LIMIT 1"
        ).fetchone()
        embedding_dim = dim_row[0] if dim_row and dim_row[0] is not None else 768

        return IndexStats(
            snippets_total=snippets_total,
            fts_rows=fts_rows,
            vec_rows=vec_rows,
            newly_embedded=newly_embedded,
            embedding_dim=embedding_dim
        )
    finally:
        conn.close()

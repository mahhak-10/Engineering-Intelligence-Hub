import hashlib
import sqlite3
import json
from pathlib import Path


class EmbeddingCache:
    def __init__(self, db_path="data/embedding_cache.db"):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        self.conn = sqlite3.connect(db_path)

        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS embeddings (
                cache_key TEXT PRIMARY KEY,
                embedding TEXT NOT NULL
            )
        """)

        self.conn.commit()

    def _key(self, model, text):
        value = model + "\n" + text
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def get(self, model, text):
        key = self._key(model, text)

        row = self.conn.execute(
            "SELECT embedding FROM embeddings WHERE cache_key = ?",
            (key,)
        ).fetchone()

        if row:
            return json.loads(row[0])

        return None

    def set(self, model, text, embedding):
        key = self._key(model, text)

        self.conn.execute(
            """
            INSERT OR REPLACE INTO embeddings
            (cache_key, embedding)
            VALUES (?, ?)
            """,
            (key, json.dumps(embedding))
        )

        self.conn.commit()

    def close(self):
        self.conn.close()
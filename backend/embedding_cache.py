
import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path


class EmbeddingCache:
    def __init__(self):
        project_root = Path(__file__).resolve().parents[1]
        data_dir = project_root / "data"
        self.db_path = Path(os.environ.get("EIH_CACHE_PATH", data_dir / "embedding_cache.db"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self.conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
        )

        # Serialize access to the shared SQLite connection.
        self.lock = threading.RLock()

        with self.lock:
            self.conn.execute(
                """
                CREATE TABLE IF NOT EXISTS embedding_cache (
                    cache_key TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL,
                    text_hash TEXT NOT NULL,
                    embedding TEXT NOT NULL
                )
                """
            )
            self.conn.commit()

    def _make_key(self, model_name, text):
        raw = f"{model_name}\n{text}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get(self, model_name, text):
        cache_key = self._make_key(model_name, text)

        with self.lock:
            row = self.conn.execute(
                """
                SELECT embedding
                FROM embedding_cache
                WHERE cache_key = ?
                """,
                (cache_key,),
            ).fetchone()

        if row is None:
            return None

        return json.loads(row[0])

    def set(self, model_name, text, embedding):
        cache_key = self._make_key(model_name, text)
        text_hash = hashlib.sha256(
            text.encode("utf-8")
        ).hexdigest()

        with self.lock:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO embedding_cache
                (cache_key, model_name, text_hash, embedding)
                VALUES (?, ?, ?, ?)
                """,
                (
                    cache_key,
                    model_name,
                    text_hash,
                    json.dumps(embedding),
                ),
            )
            self.conn.commit()

    def close(self):
        with self.lock:
            self.conn.close()

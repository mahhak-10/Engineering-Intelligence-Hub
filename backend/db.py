
import os
import ssl
import queue
import threading
from pathlib import Path
from urllib.parse import unquote, urlparse

import pg8000.dbapi
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CA_CERT = PROJECT_ROOT / "certs" / "supabase-ca.crt"

POOL_SIZE = 5
_pool = queue.Queue(maxsize=POOL_SIZE)
_pool_lock = threading.Lock()
_total_connections = 0


def _create_connection():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured")

    if not CA_CERT.is_file():
        raise FileNotFoundError(
            f"Supabase CA certificate not found: {CA_CERT}"
        )

    url = urlparse(database_url)

    ssl_context = ssl.create_default_context(
        cafile=str(CA_CERT)
    )

    return pg8000.dbapi.connect(
        user=unquote(url.username),
        password=unquote(url.password),
        host=url.hostname,
        port=url.port or 5432,
        database=url.path.lstrip("/"),
        ssl_context=ssl_context,
        timeout=20,
    )


class PooledConnection:
    def __init__(self, connection):
        self._connection = connection
        self._released = False

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def close(self):
        global _total_connections

        if self._released:
            return

        self._released = True

        try:
            self._connection.rollback()
            _pool.put_nowait(self._connection)
        except Exception:
            try:
                self._connection.close()
            except Exception:
                pass

            with _pool_lock:
                _total_connections -= 1


def get_connection():
    global _total_connections

    try:
        connection = _pool.get_nowait()
        return PooledConnection(connection)
    except queue.Empty:
        pass

    with _pool_lock:
        if _total_connections < POOL_SIZE:
            _total_connections += 1
            should_create = True
        else:
            should_create = False

    if should_create:
        try:
            return PooledConnection(_create_connection())
        except Exception:
            with _pool_lock:
                _total_connections -= 1
            raise

    try:
        connection = _pool.get(timeout=20)
        return PooledConnection(connection)
    except queue.Empty:
        raise TimeoutError("Timed out waiting for a database connection")

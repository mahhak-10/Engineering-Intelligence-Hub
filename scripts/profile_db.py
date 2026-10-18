
import time
from backend.db import get_connection

conn = get_connection()

try:
    cur = conn.cursor()

    for i in range(5):
        start = time.perf_counter()

        cur.execute("SELECT 1")
        cur.fetchone()

        elapsed = (time.perf_counter() - start) * 1000
        print(f"Query {i + 1}: {elapsed:.1f} ms")

    cur.close()
finally:
    conn.close()

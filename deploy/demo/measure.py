"""Offline Linux sizing probe. Run as python -m deploy.demo.measure."""
import csv
import resource

import uvicorn

from backend.demo import EmbeddingClient, PASSAGES, app, assets


def main():
    uvicorn.Config(app, workers=1).load()
    assets()
    encoder = EmbeddingClient(cache_enabled=False)
    with PASSAGES.open(encoding="utf-8", newline="") as data:
        encoder.embed([row["text"] for row in csv.DictReader(data)])
    encoder.embed(["界" * 600])  # Exercise the 512-token truncation boundary.
    print(f"Single-process peak RSS: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.1f} MiB")


if __name__ == "__main__":
    main()

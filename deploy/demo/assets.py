"""Provision or verify the approved, revision-pinned public BGE files."""
import hashlib
import os
import tempfile
import time
import urllib.request
from pathlib import Path


REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
ASSETS = (
    ("EIH_MODEL_PATH", "onnx/model.onnx", "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35"),
    ("EIH_TOKENIZER_PATH", "tokenizer.json", "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"),
)


def verify(path, expected):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError(f"Asset identity mismatch: {path.name}")


def assets(*, provision=False):
    for variable, remote, expected in ASSETS:
        path = Path(os.environ[variable])
        if provision and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            url = f"https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/{REVISION}/{remote}"
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                temporary = Path(tmp.name)
            try:
                for attempt in range(3):
                    try:
                        with urllib.request.urlopen(url, timeout=60) as response, temporary.open("wb") as dst:
                            if not response.geturl().startswith("https://"):
                                raise RuntimeError("HTTPS asset transport required")
                            for block in iter(lambda: response.read(1024 * 1024), b""):
                                dst.write(block)
                        break
                    except OSError:
                        if attempt == 2:
                            raise
                        time.sleep(attempt + 1)
                verify(temporary, expected)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        verify(path, expected)


if __name__ == "__main__":
    assets(provision=True)

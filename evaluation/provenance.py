"""Helpers that enforce reproducible, committed evaluation runs."""
import subprocess
from pathlib import Path


def require_clean_tree(root: Path) -> str:
    status = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=root, text=True
    )
    if status.strip():
        raise RuntimeError("Refusing evaluation: Git working tree is not clean")
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()

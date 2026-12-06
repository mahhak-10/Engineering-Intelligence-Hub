"""CLI for a fail-closed, read-only staging database preflight."""

import os

os.environ["PYTHON_DOTENV_DISABLED"] = "1"

from evaluation.staging import staging_preflight_main


if __name__ == "__main__":
    raise SystemExit(staging_preflight_main())

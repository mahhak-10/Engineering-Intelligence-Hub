"""CLI for a fail-closed, read-only staging database preflight."""

import os

os.environ["PYTHON_DOTENV_DISABLED"] = "1"

import argparse
import json
import sys

from evaluation.benchmark_routing import (
    BenchmarkRoutingError,
    add_benchmark_arguments,
    parse_benchmark_route,
    require_benchmark_execution,
)
from evaluation.staging import staging_preflight_main


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not args:
        return staging_preflight_main()
    parser = argparse.ArgumentParser(allow_abbrev=False)
    add_benchmark_arguments(parser)
    try:
        route = parse_benchmark_route(parser.parse_args(args))
        report = require_benchmark_execution(route).preflight()
    except BenchmarkRoutingError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

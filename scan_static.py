#!/usr/bin/env python3
"""Scan a repository with ASEA static analysis. Local only, no cost."""
import argparse
import json
from pathlib import Path

from asea.static_analysis import analyze_repository


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", nargs="?", default=".")
    parser.add_argument("--include-tests", action="store_true")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    result = analyze_repository(args.repo, include_tests=args.include_tests)
    print(f"Scanned {result['files_scanned']} files, "
          f"{len(result['findings'])} potential findings "
          f"{result['severity_counts']}")
    for finding in result["findings"]:
        print(f"{finding['severity']:6} {finding['rule']} "
              f"{finding['file']}:{finding['line']} {finding['message']}")
    if args.output:
        Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

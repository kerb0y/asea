#!/usr/bin/env python3
"""Lihat dan isi SQLite storage ASEA.

Contoh:
  python3 storage_cli.py --db asea.db list
  python3 storage_cli.py --db asea.db summary
  python3 storage_cli.py --db asea.db import demo-output/demo-b4.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from asea.storage import connect, get_run, list_runs, store_run, summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="asea.db")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("summary")
    imp = sub.add_parser("import")
    imp.add_argument("reports", nargs="+")
    show = sub.add_parser("show")
    show.add_argument("run_id")
    args = parser.parse_args()

    conn = connect(args.db)
    if args.command == "list":
        for run in list_runs(conn):
            print(f"{run['run_id']}  {run['config']}  {run['status']}  "
                  f"{run['duration_s']}s  {run['created_at']}")
    elif args.command == "summary":
        print(json.dumps(summary(conn), indent=2))
    elif args.command == "import":
        for path in args.reports:
            report = json.loads(Path(path).read_text(encoding="utf-8"))
            print(f"{path} -> run {store_run(conn, report)}")
    elif args.command == "show":
        report = get_run(conn, args.run_id)
        if report is None:
            print("run tidak ditemukan", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

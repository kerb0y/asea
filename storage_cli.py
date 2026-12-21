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

from asea.dashboard import render_dashboard
from asea.storage import (all_runs, connect, export_audit_csv, get_run,
                          import_audit_csv, list_runs, store_run, summary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="asea.db")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    sub.add_parser("summary")
    imp = sub.add_parser("import")
    imp.add_argument("reports", nargs="+")
    dash = sub.add_parser("dashboard")
    dash.add_argument("--out", default="dashboard.html")
    exp = sub.add_parser("audit-export")
    exp.add_argument("path")
    impa = sub.add_parser("audit-import")
    impa.add_argument("path")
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
    elif args.command == "dashboard":
        runs = all_runs(conn)
        Path(args.out).write_text(render_dashboard(runs), encoding="utf-8")
        print(f"dashboard {len(runs)} run ditulis ke {args.out}")
    elif args.command == "audit-export":
        print(f"{export_audit_csv(conn, args.path)} label diekspor ke {args.path}")
    elif args.command == "audit-import":
        print(f"{import_audit_csv(conn, args.path)} label diimpor dari {args.path}")
    elif args.command == "show":
        report = get_run(conn, args.run_id)
        if report is None:
            print("run tidak ditemukan", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

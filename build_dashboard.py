"""Build a static ASEA dashboard HTML page from run report JSON files.

Usage:
  python3 build_dashboard.py demo-output/demo-b3.json demo-output/demo-b4.json \
      --experiment demo-output/mock-experiment/experiment_results.json \
      --out demo-output/dashboard.html
"""
from __future__ import annotations

import argparse
from pathlib import Path

from asea.dashboard import load_json, render_dashboard


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", help="run report JSON files")
    parser.add_argument("--experiment", help="experiment results JSON")
    parser.add_argument("--findings", help="static findings JSON list")
    parser.add_argument("--out", default="dashboard.html")
    args = parser.parse_args()

    runs = [load_json(p) for p in args.runs]
    experiment = load_json(args.experiment) if args.experiment else None
    findings = load_json(args.findings) if args.findings else None
    html = render_dashboard(runs, experiment, findings)
    Path(args.out).write_text(html, encoding="utf-8")
    print(f"dashboard written to {args.out} ({len(html)} bytes, {len(runs)} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Plan pilot dev grading and write the model comparison report. No cost.

Dry-run by default: builds grouped grading jobs from pilot checkpoint
records and prints the plan. Grading itself reuses the staged direct
container route proven in the spike, one worker, grouped by instance image,
with checkpoint resume. That execution step is intentionally separate and
must be started explicitly; it involves no paid API either way.

With --report-only, merges any grading results already in the checkpoint
directory and writes the model comparison report.
"""
import argparse
import json
from pathlib import Path

from asea.benchmark import load_instances
from asea.grading import Checkpoint
from asea.pilot_report import (build_pilot_grading_jobs, merge_pilot_grading,
                               pilot_grading_plan_summary, write_pilot_report)

DEFAULT_GRADING_INSTANCES = (Path.home()
                             / "workspace/asea-spike/dev-retrieval/grading_instances.jsonl")
DEFAULT_PILOT_DIR = Path.home() / "workspace/asea-spike/pilot"


def load_records(pilot_dir):
    checkpoint = Checkpoint(Path(pilot_dir) / "pilot_checkpoint.jsonl")
    return list(checkpoint.done.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot-dir", default=str(DEFAULT_PILOT_DIR))
    parser.add_argument("--grading-instances", default=str(DEFAULT_GRADING_INSTANCES))
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()

    records = load_records(args.pilot_dir)
    if not records:
        print(f"No pilot records in {args.pilot_dir}. Run run_pilot.py first.")
        return 2
    grading_instances = {item["instance_id"]: item
                         for item in load_instances(args.grading_instances)}
    jobs = build_pilot_grading_jobs(records, grading_instances)
    print(json.dumps(pilot_grading_plan_summary(jobs), indent=2))

    grading_checkpoint = Checkpoint(Path(args.pilot_dir) / "pilot_grading_checkpoint.jsonl")
    grading_results = list(grading_checkpoint.done.values())
    merged = merge_pilot_grading(records, grading_results)
    report = write_pilot_report(merged, args.pilot_dir)
    print(f"Recommendation: {report['recommendation'] or 'inconclusive'}")
    print(report["recommendation_reason"])
    if not args.report_only:
        print("Dry-run plan only. No grading container was started and no cost incurred.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

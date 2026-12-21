#!/usr/bin/env python3
"""ASEA pilot runner. Dry-run by default.

Examples:
  python3 run_pilot.py                      # plan only, no API call
  python3 run_pilot.py --mock               # end-to-end with MockLLM, no API
  python3 run_pilot.py --execute --budget-cap 10
  python3 run_pilot.py --execute --budget-cap 15 --include-revision

Execution refuses to start without an explicit positive budget cap and the
provider API keys in the environment. The cap is shared across all models.
Checkpointing makes an interrupted pilot resumable without repeating calls.
"""
import argparse
import json
import os
import sys
from pathlib import Path

from asea.benchmark import load_instances
from asea.grading import Checkpoint
from asea.llm import MockLLM
from asea.pilot import (PILOT_MODELS, pilot_job_id, pilot_plan, pilot_summary,
                        run_pilot_instance, select_pilot_instances)
from asea.providers import ENV_KEYS, make_adapter
from evaluate_dev import checkout, ensure_repo

ROOT = Path(__file__).resolve().parent
DEFAULT_INSTANCES = Path.home() / "workspace/asea-spike/dev-retrieval/instances.jsonl"
DEFAULT_REPOS = Path.home() / "workspace/asea-spike/dev-repos"
DEFAULT_OUTPUT = Path.home() / "workspace/asea-spike/pilot"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instances", default=str(DEFAULT_INSTANCES))
    parser.add_argument("--repos-dir", default=str(DEFAULT_REPOS))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--include-revision", action="store_true")
    parser.add_argument("--mock", action="store_true",
                        help="run end-to-end with MockLLM, no API call")
    parser.add_argument("--execute", action="store_true",
                        help="actually call provider APIs, requires budget cap")
    parser.add_argument("--budget-cap", type=float, default=None,
                        help="hard shared cap in USD, required with --execute")
    args = parser.parse_args()

    instances = select_pilot_instances(load_instances(args.instances), args.count)
    plan = pilot_plan(instances, include_revision=args.include_revision)
    print(json.dumps(plan, indent=2))

    if not args.mock and not args.execute:
        print("Dry-run only. No API call was made.")
        print("To execute: python3 run_pilot.py --execute --budget-cap 10")
        return 0

    if args.execute:
        if not args.budget_cap or args.budget_cap <= 0:
            print("Refusing to execute without a positive --budget-cap.",
                  file=sys.stderr)
            return 2
        missing = [ENV_KEYS[provider] for provider, _ in PILOT_MODELS
                   if not os.environ.get(ENV_KEYS[provider])]
        if missing:
            print(f"Refusing to execute, missing environment keys: {sorted(set(missing))}",
                  file=sys.stderr)
            return 2

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = Checkpoint(output_dir / "pilot_checkpoint.jsonl")
    records = []
    spent = sum(entry.get("cost_usd", 0.0) for entry in checkpoint.done.values())
    models = [("mock", "mock-deterministic-1")] if args.mock else PILOT_MODELS
    for instance in instances:
        repo_path = ensure_repo(Path(args.repos_dir), instance["repo"])
        checkout(repo_path, instance["base_commit"])
        for provider, model in models:
            job_id = pilot_job_id(instance["instance_id"], provider, model,
                                  args.include_revision)
            if checkpoint.is_done(job_id):
                print("skip completed", instance["instance_id"], model)
                records.append(checkpoint.done[job_id])
                continue
            if args.mock:
                adapter = MockLLM()
            else:
                remaining = args.budget_cap - spent
                if remaining <= 0:
                    print("Budget cap reached, stopping before next call.")
                    break
                adapter = make_adapter(provider, model, remaining)
            record = run_pilot_instance(instance, repo_path, adapter,
                                        include_revision=args.include_revision)
            record["job_id"] = job_id
            checkpoint.append(record)
            records.append(record)
            spent += record["cost_usd"]
            print(instance["instance_id"], model,
                  "schema", record["schema_valid"],
                  "applied", record["patch_applied"],
                  "cost", round(record["cost_usd"], 4),
                  "error", record["error"])
    summary = pilot_summary(records)
    (output_dir / "pilot_summary.json").write_text(
        json.dumps({"plan": plan, "summary": summary}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Total spent ${spent:.4f}. Records in {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

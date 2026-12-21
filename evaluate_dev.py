#!/usr/bin/env python3
"""Dev retrieval evaluation on SWE-bench Lite dev instances. No paid API.

Clones each repository once (partial clone), checks out each base commit,
indexes the snapshot, runs retrieval configs B0 to B3 on the sanitized issue,
and scores ranked files and symbols against gold patch locations.
B0 has no retrieval ranking by design, so its metrics are reported as zero
with an explicit note. Ranked lists are filtered to non-test source files.
"""
import argparse
import json
import statistics
import subprocess
import time
from pathlib import Path

from asea.benchmark import (generation_view, gold_source_files, gold_symbols,
                            is_test_path, load_instances, rank_metrics)
from asea.repo_index import index_repository
from asea.retrieval import retrieve

CONFIGS = ["B0", "B1", "B2", "B3"]


def ensure_repo(repos_dir, repo):
    name = repo.replace("/", "__")
    path = repos_dir / name
    if not (path / ".git").exists():
        subprocess.run(["git", "clone", "--filter=blob:none", "--no-checkout",
                        f"https://github.com/{repo}.git", str(path)],
                       check=True, capture_output=True, text=True, timeout=900)
    return path


def checkout(path, commit):
    subprocess.run(["git", "-C", str(path), "sparse-checkout", "init", "--no-cone"],
                   check=False, capture_output=True, text=True, timeout=60)
    subprocess.run(["git", "-C", str(path), "sparse-checkout", "set", "--no-cone", "*.py"],
                   check=False, capture_output=True, text=True, timeout=60)
    subprocess.run(["git", "-C", str(path), "checkout", "-f", "-q", commit],
                   check=True, capture_output=True, text=True, timeout=900)
    subprocess.run(["git", "-C", str(path), "clean", "-fdq"],
                   check=True, capture_output=True, text=True, timeout=300)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instances", required=True)
    parser.add_argument("--repos-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    instances = load_instances(args.instances)
    repos_dir = Path(args.repos_dir)
    output_dir = Path(args.output_dir)
    repos_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    per_instance = []
    for instance in instances:
        started = time.time()
        repo_path = ensure_repo(repos_dir, instance["repo"])
        checkout(repo_path, instance["base_commit"])
        index = index_repository(repo_path)
        view = generation_view(instance)
        gold_f = gold_source_files(instance["patch"])
        gold_s = gold_symbols(index, instance["patch"])
        record = {
            "instance_id": instance["instance_id"],
            "repo": instance["repo"],
            "symbols_indexed": len(index.symbols),
            "files_indexed": len(index.files),
            "parse_errors": len(index.parse_errors),
            "gold_files": gold_f,
            "gold_symbols": gold_s,
            "configs": {},
        }
        for config in CONFIGS:
            result = retrieve(index, view["issue"], config, top_k=500)
            ranked_symbols = [e["symbol_id"] for e in result["ranked_symbols"]
                              if not is_test_path(e["file"])]
            ranked_files = []
            for entry in result["ranked_symbols"]:
                if is_test_path(entry["file"]):
                    continue
                if entry["file"] not in ranked_files:
                    ranked_files.append(entry["file"])
            record["configs"][config] = {
                "file_metrics": rank_metrics(ranked_files, gold_f),
                "symbol_metrics": rank_metrics(ranked_symbols, gold_s),
                "top_files": ranked_files[:5],
                "top_symbols": ranked_symbols[:5],
                "context_tokens_approx": result["context_tokens_approx"],
            }
        record["duration_s"] = round(time.time() - started, 1)
        per_instance.append(record)
        print(instance["instance_id"],
              {c: record["configs"][c]["file_metrics"]["first_gold_rank"]
               for c in CONFIGS},
              record["duration_s"], "s", flush=True)

    summary = {}
    for config in CONFIGS:
        summary[config] = {}
        for level in ["file_metrics", "symbol_metrics"]:
            rows = [r["configs"][config][level] for r in per_instance
                    if r["configs"][config][level] is not None]
            summary[config][level] = {
                "n": len(rows),
                "top1": round(statistics.mean(r["top1"] for r in rows), 4),
                "top5": round(statistics.mean(r["top5"] for r in rows), 4),
                "mrr": round(statistics.mean(r["reciprocal_rank"] for r in rows), 4),
            }
    report = {"instances": len(per_instance), "summary": summary,
              "per_instance": per_instance}
    (output_dir / "dev_retrieval_results.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")

    lines = ["# Dev retrieval evaluation, SWE-bench Lite dev", "",
             f"Instances: {len(per_instance)}. No paid API. B0 has no retrieval "
             "ranking by design, so B0 metrics are zero and not comparable as "
             "retrieval. Ranked lists filtered to non-test source files. "
             "Gold symbols are base-snapshot symbols overlapping gold hunks.", "",
             "| Config | File Top-1 | File Top-5 | File MRR | Symbol Top-1 | Symbol Top-5 | Symbol MRR |",
             "|---|---|---|---|---|---|---|"]
    for config in CONFIGS:
        f = summary[config]["file_metrics"]
        s = summary[config]["symbol_metrics"]
        lines.append(f"| {config} | {f['top1']:.3f} | {f['top5']:.3f} | {f['mrr']:.3f} "
                     f"| {s['top1']:.3f} | {s['top5']:.3f} | {s['mrr']:.3f} |")
    lines += ["", "Per instance first gold file rank:", "",
              "| Instance | Repo | B1 | B2 | B3 | Gold files |",
              "|---|---|---|---|---|---|"]
    for record in per_instance:
        ranks = [str(record["configs"][c]["file_metrics"]["first_gold_rank"])
                 for c in ["B1", "B2", "B3"]]
        lines.append(f"| {record['instance_id']} | {record['repo']} | "
                     + " | ".join(ranks)
                     + f" | {', '.join(record['gold_files'])} |")
    (output_dir / "DEV_RETRIEVAL_REPORT.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

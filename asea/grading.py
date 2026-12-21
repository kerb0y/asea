"""Staged grading integration: plan, checkpoint, resource guards, merging.

The actual container execution route proven in the spike is direct
single-container-command grading with staged image download, load, grade,
and cleanup, one worker. This module owns the deterministic bookkeeping
around that route so a long grading run can resume safely. It never starts
grading by itself and never runs parallel workers.
"""
import hashlib
import json
import shutil
from pathlib import Path

MIN_DISK_FREE_GB = 30
MIN_MEM_AVAILABLE_GIB = 0.25
MAX_CONSECUTIVE_INFRA_FAILURES = 2


def grading_job_id(run_id, instance_id, config, patch):
    digest = hashlib.sha256(
        f"{run_id}|{instance_id}|{config}|{patch}".encode()).hexdigest()
    return digest[:16]


def build_grading_plan(records, instances_by_id, run_id):
    """One grading job per record, grouped by instance so each image loads once."""
    jobs = []
    for record in records:
        instance = instances_by_id[record["instance_id"]]
        jobs.append({
            "job_id": grading_job_id(run_id, record["instance_id"],
                                     record["config"],
                                     record.get("final_patch", "")),
            "run_id": run_id,
            "instance_id": record["instance_id"],
            "config": record["config"],
            "image": instance["image"],
            "repo": instance["repo"],
            "fail_to_pass_total": len(instance["FAIL_TO_PASS"]),
            "pass_to_pass_total": len(instance["PASS_TO_PASS"]),
            "patch_bytes": len(record.get("final_patch", "").encode()),
            "empty_patch": not record.get("final_patch", "").strip(),
        })
    jobs.sort(key=lambda job: (job["instance_id"], job["config"]))
    return jobs


def plan_summary(jobs):
    instances = sorted({job["instance_id"] for job in jobs})
    return {
        "jobs": len(jobs),
        "instances": len(instances),
        "image_loads_if_grouped": len(instances),
        "empty_patches": sum(1 for job in jobs if job["empty_patch"]),
        "total_fail_to_pass": sum(job["fail_to_pass_total"] for job in jobs),
        "total_pass_to_pass": sum(job["pass_to_pass_total"] for job in jobs),
        "max_pass_to_pass_single_job": max(
            (job["pass_to_pass_total"] for job in jobs), default=0),
        "workers": 1,
    }


class Checkpoint:
    """Append-only JSONL checkpoint. Completed job IDs are skipped on resume."""

    def __init__(self, path):
        self.path = Path(path)
        self.done = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    entry = json.loads(line)
                    self.done[entry["job_id"]] = entry

    def is_done(self, job_id):
        return job_id in self.done

    def append(self, entry):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
        self.done[entry["job_id"]] = entry


def resource_guard(disk_free_gb=None, mem_available_gib=None, path="."):
    """Return a stop reason string, or None when grading may proceed."""
    if disk_free_gb is None:
        disk_free_gb = shutil.disk_usage(path).free / 1e9
    if disk_free_gb < MIN_DISK_FREE_GB:
        return f"disk free {disk_free_gb:.1f} GB below {MIN_DISK_FREE_GB} GB floor"
    if mem_available_gib is not None and mem_available_gib < MIN_MEM_AVAILABLE_GIB:
        return (f"memory available {mem_available_gib:.2f} GiB below "
                f"{MIN_MEM_AVAILABLE_GIB} GiB floor")
    return None


def mem_available_gib():
    try:
        for line in open("/proc/meminfo", encoding="utf-8"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1048576
    except OSError:
        pass
    return None


def classify_grading_result(result):
    """Infrastructure failure is separate from a patch that simply fails tests."""
    if result.get("error") or not result.get("valid_log", False):
        return "infrastructure_error"
    if result.get("resolved"):
        return "resolved"
    if result.get("fail_to_pass_passed", 0) < result.get("fail_to_pass_total", 0):
        return "fail_to_pass_failed"
    return "regression"


def merge_grading_into_records(records, grading_results):
    """Attach grading outcomes to experiment records by instance and config."""
    by_key = {(r["instance_id"], r["config"]): r for r in grading_results}
    merged = []
    for record in records:
        updated = dict(record)
        result = by_key.get((record["instance_id"], record["config"]))
        if result:
            updated.update({
                "resolved": bool(result.get("resolved")),
                "fail_to_pass_passed": result.get("fail_to_pass_passed"),
                "fail_to_pass_total": result.get("fail_to_pass_total"),
                "pass_to_pass_passed": result.get("pass_to_pass_passed"),
                "pass_to_pass_total": result.get("pass_to_pass_total"),
                "infrastructure_error": classify_grading_result(result) == "infrastructure_error",
                "grading_class": classify_grading_result(result),
            })
        merged.append(updated)
    return merged

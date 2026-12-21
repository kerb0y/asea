"""Pilot runner preparation. Dry-run by default, no API call without opt-in.

The pilot compares candidate models under the same B3 scaffold on 12
deterministically selected Lite dev instances, optionally with one B4
revision attempt. Execution requires an explicit budget cap and provider
API keys in the environment. A shared cap is enforced across all models:
each adapter receives only the remaining budget.
"""
import hashlib
import json
import subprocess
import time
from collections import defaultdict
from pathlib import Path

from .benchmark import generation_view
from .grading import Checkpoint
from .providers import estimate_cost_usd
from .repo_index import index_repository
from .retrieval import approx_tokens, retrieve
from .sanitizer import sanitize_context
from .validators import ValidationError, validate_patch, validate_root_cause

PILOT_MODELS = [
    ("anthropic", "claude-sonnet-5-5"),
    ("openai", "gpt-6.2-sol"),
    ("gemini", "gemini-4-hydrogen"),
    ("openai", "gpt-6-luna"),
]
EXPECTED_INPUT_TOKENS_PER_INSTANCE = 50222
EXPECTED_OUTPUT_TOKENS_PER_INSTANCE = 3500
REVISION_INPUT_TOKENS = 28000
REVISION_OUTPUT_TOKENS = 2000


def select_pilot_instances(instances, count=12):
    """Round-robin across repositories, instance IDs sorted within repo."""
    by_repo = defaultdict(list)
    for instance in instances:
        by_repo[instance["repo"]].append(instance)
    for repo in by_repo:
        by_repo[repo].sort(key=lambda item: item["instance_id"])
    selected = []
    repos = sorted(by_repo)
    round_index = 0
    while len(selected) < count:
        progressed = False
        for repo in repos:
            if round_index < len(by_repo[repo]) and len(selected) < count:
                selected.append(by_repo[repo][round_index])
                progressed = True
        if not progressed:
            break
        round_index += 1
    return selected


def pilot_plan(instances, models=None, include_revision=False):
    models = models or PILOT_MODELS
    per_model = {}
    for provider, model in models:
        input_tokens = EXPECTED_INPUT_TOKENS_PER_INSTANCE * len(instances)
        output_tokens = EXPECTED_OUTPUT_TOKENS_PER_INSTANCE * len(instances)
        if include_revision:
            input_tokens += REVISION_INPUT_TOKENS * len(instances)
            output_tokens += REVISION_OUTPUT_TOKENS * len(instances)
        per_model[model] = {
            "provider": provider,
            "instances": len(instances),
            "expected_input_tokens": input_tokens,
            "expected_output_tokens": output_tokens,
            "expected_cost_usd": estimate_cost_usd(model, input_tokens, output_tokens),
        }
    return {
        "instances": [item["instance_id"] for item in instances],
        "repositories": sorted({item["repo"] for item in instances}),
        "config": "B3+B4-revision" if include_revision else "B3",
        "models": per_model,
        "expected_total_cost_usd": sum(m["expected_cost_usd"] for m in per_model.values()),
        "note": "expected cost uses conservative approx_tokens; hard cap is enforced separately",
    }


def pilot_job_id(instance_id, provider, model, include_revision):
    raw = f"{instance_id}|{provider}|{model}|{include_revision}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def patch_apply_check(repo_path, patch):
    if not patch or not patch.strip():
        return False, "empty patch"
    process = subprocess.run(
        ["git", "apply", "--check", "-"], cwd=repo_path, input=patch,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    return process.returncode == 0, process.stdout[-1000:]


def run_pilot_instance(instance, repo_path, adapter, include_revision=False):
    """One model on one dev instance. Generation view only, no gold fields."""
    started = time.time()
    view = generation_view(instance)
    index = index_repository(repo_path)
    retrieval = retrieve(index, view["issue"], "B3", token_budget=24000)
    context = sanitize_context({
        "issue": view["issue"], "config": "B3",
        "ranked_symbols": retrieval["ranked_symbols"],
        "ranked_files": retrieval["ranked_files"],
        "context_text": retrieval["context_text"],
    })
    record = {
        "instance_id": instance["instance_id"],
        "repo": instance["repo"],
        "provider": getattr(adapter, "provider", "mock"),
        "model": getattr(adapter, "model", "mock"),
        "include_revision": include_revision,
        "context_tokens_approx": retrieval["context_tokens_approx"],
        "schema_valid": False, "patch_valid": False, "patch_applied": False,
        "attempts": 0, "error": None,
    }
    try:
        root_cause = adapter.root_cause(context)
        validate_root_cause(root_cause, index)
        record["schema_valid"] = True
        record["root_cause"] = root_cause
        patch = adapter.generate_patch(context, root_cause)
        record["attempts"] = 1
        while True:
            try:
                files_changed = validate_patch(patch)
                record["patch_valid"] = True
                record["files_changed"] = files_changed
            except ValidationError as exc:
                record["patch_valid"] = False
                record["error"] = str(exc)
                files_changed = []
            applied, output = patch_apply_check(repo_path, patch) if files_changed else (False, record["error"] or "")
            record["patch_applied"] = applied
            record["apply_output_tail"] = output
            record["final_patch"] = patch
            if applied or not include_revision or record["attempts"] >= 2:
                break
            failure = {"failure_class": "patch_apply" if files_changed else "invalid_patch",
                       "output_tail": output}
            patch = adapter.revise_patch(context, root_cause, patch, failure)
            record["attempts"] += 1
    except Exception as exc:  # recorded, never hidden
        record["error"] = f"{type(exc).__name__}: {exc}"
    calls = list(getattr(adapter, "calls", []))
    record["llm_calls"] = calls
    record["input_tokens_approx"] = sum(c.get("input_tokens_approx", 0) for c in calls)
    record["output_tokens_approx"] = sum(c.get("output_tokens_approx", 0) for c in calls)
    record["cost_usd"] = sum(c.get("cost_usd", 0.0) for c in calls)
    record["duration_s"] = round(time.time() - started, 3)
    return record


def pilot_summary(records):
    summary = {}
    for record in records:
        model = record["model"]
        bucket = summary.setdefault(model, {
            "n": 0, "schema_valid": 0, "patch_valid": 0, "patch_applied": 0,
            "total_cost_usd": 0.0, "total_duration_s": 0.0, "errors": 0})
        bucket["n"] += 1
        bucket["schema_valid"] += bool(record["schema_valid"])
        bucket["patch_valid"] += bool(record["patch_valid"])
        bucket["patch_applied"] += bool(record["patch_applied"])
        bucket["total_cost_usd"] += record["cost_usd"]
        bucket["total_duration_s"] += record["duration_s"]
        bucket["errors"] += bool(record["error"])
    for bucket in summary.values():
        n = bucket["n"]
        bucket["schema_valid_rate"] = bucket["schema_valid"] / n
        bucket["patch_apply_rate"] = bucket["patch_applied"] / n
        bucket["mean_duration_s"] = bucket["total_duration_s"] / n
        bucket["cost_per_attempted_usd"] = bucket["total_cost_usd"] / n
    return summary

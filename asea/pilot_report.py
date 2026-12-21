"""Pilot grading plan and model comparison report. No cost by construction.

Grading jobs group pilot patches by instance so each dev image loads once.
The comparison report applies the pre-registered selection rule: schema
validity first, then dev resolved rate, patch apply rate, regression rate,
and cost per resolved issue. With 12 instances, small differences are
inconclusive and the report says so instead of inventing a winner.
"""
import json
import statistics
from pathlib import Path

from .grading import classify_grading_result, grading_job_id
from .stats import mcnemar_exact, paired_bootstrap_diff


def build_pilot_grading_jobs(pilot_records, grading_instances_by_id, run_id="pilot"):
    jobs = []
    for record in pilot_records:
        instance = grading_instances_by_id[record["instance_id"]]
        jobs.append({
            "job_id": grading_job_id(run_id, record["instance_id"],
                                     record["model"],
                                     record.get("final_patch", "")),
            "run_id": run_id,
            "instance_id": record["instance_id"],
            "model": record["model"],
            "provider": record.get("provider"),
            "image": instance["image"],
            "repo": instance["repo"],
            "fail_to_pass_total": len(instance["FAIL_TO_PASS"]),
            "pass_to_pass_total": len(instance["PASS_TO_PASS"]),
            "empty_patch": not record.get("final_patch", "").strip(),
            "patch_applied_locally": bool(record.get("patch_applied")),
        })
    jobs.sort(key=lambda job: (job["instance_id"], job["model"]))
    return jobs


def pilot_grading_plan_summary(jobs):
    instances = sorted({job["instance_id"] for job in jobs})
    return {
        "jobs": len(jobs),
        "instances": len(instances),
        "models": sorted({job["model"] for job in jobs}),
        "image_loads_if_grouped": len(instances),
        "total_fail_to_pass": sum(job["fail_to_pass_total"] for job in jobs),
        "total_pass_to_pass": sum(job["pass_to_pass_total"] for job in jobs),
        "workers": 1,
        "cost_usd": 0.0,
        "note": "grading runs locally in staged containers, no paid API involved",
    }


def merge_pilot_grading(pilot_records, grading_results):
    by_key = {(r["instance_id"], r["model"]): r for r in grading_results}
    merged = []
    for record in pilot_records:
        updated = dict(record)
        result = by_key.get((record["instance_id"], record["model"]))
        if result:
            updated.update({
                "resolved": bool(result.get("resolved")),
                "fail_to_pass_passed": result.get("fail_to_pass_passed"),
                "fail_to_pass_total": result.get("fail_to_pass_total"),
                "pass_to_pass_passed": result.get("pass_to_pass_passed"),
                "pass_to_pass_total": result.get("pass_to_pass_total"),
                "grading_class": classify_grading_result(result),
                "infrastructure_error": classify_grading_result(result) == "infrastructure_error",
            })
        merged.append(updated)
    return merged


def model_comparison(records):
    models = sorted({record["model"] for record in records})
    comparison = {}
    for model in models:
        rows = [r for r in records if r["model"] == model]
        graded = [r for r in rows if "resolved" in r and not r.get("infrastructure_error")]
        resolved = sum(1 for r in graded if r["resolved"])
        regressions = sum(1 for r in graded if r.get("grading_class") == "regression")
        total_cost = sum(r.get("cost_usd", 0.0) for r in rows)
        comparison[model] = {
            "n": len(rows),
            "graded": len(graded),
            "schema_valid_rate": statistics.mean(1.0 if r["schema_valid"] else 0.0 for r in rows),
            "patch_apply_rate": statistics.mean(1.0 if r["patch_applied"] else 0.0 for r in rows),
            "resolved": resolved,
            "resolved_rate": resolved / len(graded) if graded else None,
            "regression_rate": regressions / len(graded) if graded else None,
            "mean_attempts": statistics.mean(r["attempts"] for r in rows),
            "mean_duration_s": statistics.mean(r["duration_s"] for r in rows),
            "mean_input_tokens": statistics.mean(r.get("input_tokens_approx", 0) for r in rows),
            "mean_output_tokens": statistics.mean(r.get("output_tokens_approx", 0) for r in rows),
            "total_cost_usd": total_cost,
            "cost_per_attempted_usd": total_cost / len(rows),
            "cost_per_resolved_usd": total_cost / resolved if resolved else None,
            "infrastructure_errors": sum(1 for r in rows if r.get("infrastructure_error")),
            "errors": sum(1 for r in rows if r.get("error")),
        }
    return comparison


def recommend_model(comparison):
    """Pre-registered rule. Returns model name or None when inconclusive."""
    eligible = {model: stats for model, stats in comparison.items()
                if stats["graded"] > 0 and stats["schema_valid_rate"] >= 0.9}
    if not eligible:
        return None, "no model meets schema validity and grading requirements yet"
    ranked = sorted(eligible.items(), key=lambda item: (
        -(item[1]["resolved_rate"] or 0),
        -item[1]["patch_apply_rate"],
        item[1]["regression_rate"] or 0,
        item[1]["cost_per_resolved_usd"] if item[1]["cost_per_resolved_usd"] is not None else float("inf"),
    ))
    best_model, best = ranked[0]
    if len(ranked) > 1:
        second = ranked[1][1]
        gap = (best["resolved_rate"] or 0) - (second["resolved_rate"] or 0)
        if gap < 2 / max(best["graded"], 1):
            return None, (f"top models within {gap:.3f} resolved rate on "
                          f"{best['graded']} graded instances, inconclusive; "
                          "prefer clearer snapshot pinning and lower cost")
    return best_model, "highest dev resolved rate under the pre-registered rule"


def paired_model_comparisons(records, reference_model):
    results = {}
    by_key = {(r["instance_id"], r["model"]): r for r in records if "resolved" in r}
    instance_ids = sorted({r["instance_id"] for r in records})
    for model in sorted({r["model"] for r in records}):
        if model == reference_model:
            continue
        a_values, b_values = [], []
        for instance_id in instance_ids:
            row_a = by_key.get((instance_id, model))
            row_b = by_key.get((instance_id, reference_model))
            if row_a and row_b:
                a_values.append(float(bool(row_a["resolved"])))
                b_values.append(float(bool(row_b["resolved"])))
        if a_values:
            results[model] = {
                "n": len(a_values),
                "bootstrap": paired_bootstrap_diff(a_values, b_values, resamples=2000),
                "mcnemar": mcnemar_exact([bool(v) for v in a_values],
                                         [bool(v) for v in b_values]),
            }
    return results


def write_pilot_report(records, output_dir, reference_model="claude-sonnet-5-5"):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    comparison = model_comparison(records)
    recommendation, reason = recommend_model(comparison)
    report = {
        "comparison": comparison,
        "recommendation": recommendation,
        "recommendation_reason": reason,
        "paired_vs_reference": paired_model_comparisons(records, reference_model),
        "reference_model": reference_model,
        "records": records,
    }
    (output_dir / "pilot_model_comparison.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    lines = ["# ASEA pilot model comparison", "",
             "| Model | n | Graded | Schema valid | Patch apply | Resolved rate | Regression rate | Mean latency s | Cost per attempted | Cost per resolved |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for model, stats in comparison.items():
        def fmt(value, digits=3):
            return "n/a" if value is None else f"{value:.{digits}f}"
        lines.append(
            f"| {model} | {stats['n']} | {stats['graded']} "
            f"| {stats['schema_valid_rate']:.3f} | {stats['patch_apply_rate']:.3f} "
            f"| {fmt(stats['resolved_rate'])} | {fmt(stats['regression_rate'])} "
            f"| {stats['mean_duration_s']:.1f} | {stats['cost_per_attempted_usd']:.4f} "
            f"| {fmt(stats['cost_per_resolved_usd'], 4)} |")
    lines += ["", f"Recommendation: {recommendation or 'inconclusive'}. {reason}.",
              "", "Pilot instances are development instances. Resolved rate here "
              "selects the primary model for the frozen ablation and is not a "
              "formal benchmark result."]
    (output_dir / "PILOT_MODEL_COMPARISON.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    return report

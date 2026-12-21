"""Experiment runner records, summaries, primary comparisons, and reports.

A record is one configuration run on one instance. Records carry localization
metrics, repair outcome, attempts, token use, cost, and time. The runner is
provider agnostic: it consumes pipeline reports plus grading outcomes and
never calls a paid API by itself.
"""
import json
import statistics
from pathlib import Path

from .stats import holm_adjust, mcnemar_exact, paired_bootstrap_diff, wilcoxon_signed_rank

CONFIGS = ["B0", "B1", "B2", "B3", "B4"]
PRIMARY_COMPARISONS = [
    ("localization_file_rr", "B3", "B1"),
    ("localization_file_rr", "B3", "B2"),
    ("resolved", "B3", "B1"),
    ("resolved", "B3", "B2"),
    ("resolved", "B4", "B3"),
]


def record_from_pipeline(instance_id, pipeline_report, grading=None,
                         price_per_million_input=0.0, price_per_million_output=0.0):
    calls = pipeline_report.get("llm_calls", [])
    input_tokens = sum(c.get("input_tokens_approx", 0) for c in calls)
    output_tokens = sum(c.get("output_tokens_approx", 0) for c in calls)
    cost = (input_tokens * price_per_million_input
            + output_tokens * price_per_million_output) / 1_000_000
    attempts = pipeline_report.get("attempts", [])
    final_patch = attempts[-1].get("diff", "") if attempts else ""
    grading = grading or {}
    return {
        "instance_id": instance_id,
        "config": pipeline_report["config"],
        "status": pipeline_report["status"],
        "resolved": bool(grading.get("resolved", pipeline_report["status"] == "verified")),
        "fail_to_pass_passed": grading.get("fail_to_pass_passed"),
        "fail_to_pass_total": grading.get("fail_to_pass_total"),
        "pass_to_pass_passed": grading.get("pass_to_pass_passed"),
        "pass_to_pass_total": grading.get("pass_to_pass_total"),
        "localization_file_rr": grading.get("localization_file_rr"),
        "localization_symbol_rr": grading.get("localization_symbol_rr"),
        "attempts": len(attempts),
        "patch_valid": bool(attempts and attempts[-1].get("patch_valid")),
        "patch_applied": bool(attempts and attempts[-1].get("patch_applied")),
        "final_patch": final_patch,
        "input_tokens_approx": input_tokens,
        "output_tokens_approx": output_tokens,
        "cost_usd": cost,
        "duration_s": pipeline_report.get("duration_s", 0.0),
        "failure_class": attempts[-1].get("failure_class") if attempts else None,
        "infrastructure_error": bool(grading.get("infrastructure_error", False)),
    }


def _mean(values):
    values = [v for v in values if v is not None]
    return statistics.mean(values) if values else None


def summarize(records):
    summary = {}
    for config in CONFIGS:
        rows = [r for r in records if r["config"] == config]
        if not rows:
            continue
        resolved = sum(1 for r in rows if r["resolved"])
        total_cost = sum(r["cost_usd"] for r in rows)
        summary[config] = {
            "n": len(rows),
            "resolved": resolved,
            "resolved_rate": resolved / len(rows),
            "localization_file_mrr": _mean([r.get("localization_file_rr") for r in rows]),
            "localization_symbol_mrr": _mean([r.get("localization_symbol_rr") for r in rows]),
            "patch_apply_rate": _mean([1.0 if r["patch_applied"] else 0.0 for r in rows]),
            "mean_attempts": _mean([r["attempts"] for r in rows]),
            "mean_duration_s": _mean([r["duration_s"] for r in rows]),
            "total_cost_usd": total_cost,
            "cost_per_attempted_usd": total_cost / len(rows),
            "cost_per_resolved_usd": total_cost / resolved if resolved else None,
            "infrastructure_errors": sum(1 for r in rows if r["infrastructure_error"]),
        }
    return summary


def _paired(records, metric, config_a, config_b):
    by_key = {(r["instance_id"], r["config"]): r for r in records}
    instance_ids = sorted({r["instance_id"] for r in records})
    a_values, b_values = [], []
    for instance_id in instance_ids:
        row_a = by_key.get((instance_id, config_a))
        row_b = by_key.get((instance_id, config_b))
        if not row_a or not row_b:
            continue
        value_a = row_a.get(metric)
        value_b = row_b.get(metric)
        if value_a is None or value_b is None:
            continue
        a_values.append(float(value_a))
        b_values.append(float(value_b))
    return a_values, b_values


def primary_comparisons(records, resamples=10000, seed=20261221):
    comparisons = []
    for metric, config_a, config_b in PRIMARY_COMPARISONS:
        a_values, b_values = _paired(records, metric, config_a, config_b)
        if not a_values:
            comparisons.append({"metric": metric, "a": config_a, "b": config_b,
                                "n": 0, "note": "no paired records"})
            continue
        bootstrap = paired_bootstrap_diff(a_values, b_values,
                                          resamples=resamples, seed=seed)
        entry = {"metric": metric, "a": config_a, "b": config_b,
                 "n": len(a_values), "bootstrap": bootstrap,
                 "p_value": bootstrap["p_value"]}
        if metric == "resolved":
            entry["mcnemar"] = mcnemar_exact(
                [bool(v) for v in a_values], [bool(v) for v in b_values])
            entry["p_value"] = entry["mcnemar"]["p_value"]
        comparisons.append(entry)
    p_values = [c["p_value"] for c in comparisons if "p_value" in c]
    adjusted = holm_adjust(p_values)
    index = 0
    for comparison in comparisons:
        if "p_value" in comparison:
            comparison["p_value_holm"] = adjusted[index]
            index += 1
    return comparisons


def cost_time_comparisons(records):
    results = {}
    for config_a, config_b in [("B3", "B1"), ("B3", "B2"), ("B4", "B3")]:
        entry = {}
        for metric in ["cost_usd", "duration_s"]:
            a_values, b_values = _paired(records, metric, config_a, config_b)
            if a_values:
                entry[metric] = wilcoxon_signed_rank(a_values, b_values)
        results[f"{config_a}_vs_{config_b}"] = entry
    return results


def write_report(records, output_dir, title="ASEA experiment report"):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(records)
    comparisons = primary_comparisons(records)
    report = {"summary": summary, "primary_comparisons": comparisons,
              "cost_time_comparisons": cost_time_comparisons(records),
              "records": records}
    (output_dir / "experiment_results.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    lines = [f"# {title}", "",
             "| Config | n | Resolved rate | File MRR | Symbol MRR | Patch apply | Mean attempts | Cost per attempted | Cost per resolved |",
             "|---|---|---|---|---|---|---|---|---|"]
    for config in CONFIGS:
        if config not in summary:
            continue
        row = summary[config]
        def fmt(value, digits=3):
            return "n/a" if value is None else f"{value:.{digits}f}"
        lines.append(
            f"| {config} | {row['n']} | {row['resolved_rate']:.3f} "
            f"| {fmt(row['localization_file_mrr'])} | {fmt(row['localization_symbol_mrr'])} "
            f"| {row['patch_apply_rate']:.3f} | {row['mean_attempts']:.2f} "
            f"| {row['cost_per_attempted_usd']:.4f} | {fmt(row['cost_per_resolved_usd'], 4)} |")
    lines += ["", "Primary paired comparisons, Holm corrected within family:", "",
              "| Metric | Comparison | n | Mean diff | 95% CI | p | Holm p |",
              "|---|---|---|---|---|---|---|"]
    for comparison in comparisons:
        if comparison["n"] == 0:
            lines.append(f"| {comparison['metric']} | {comparison['a']} vs {comparison['b']} "
                         f"| 0 | n/a | n/a | n/a | n/a |")
            continue
        boot = comparison["bootstrap"]
        lines.append(
            f"| {comparison['metric']} | {comparison['a']} vs {comparison['b']} "
            f"| {comparison['n']} | {boot['mean_diff']:.4f} "
            f"| [{boot['ci_low']:.4f}, {boot['ci_high']:.4f}] "
            f"| {comparison['p_value']:.4f} | {comparison['p_value_holm']:.4f} |")
    lines += ["", "Cost denominators are explicit: cost per attempted issue divides "
              "by all attempted instances, cost per resolved issue divides by "
              "resolved instances only."]
    (output_dir / "EXPERIMENT_REPORT.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    return report

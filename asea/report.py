"""JSON and Markdown run reports."""
import json
from pathlib import Path


def write_report(report: dict, output_dir, name: str) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{name}.json"
    md_path = output_dir / f"{name}.md"
    json_path.write_text(json.dumps(report, indent=2))
    md_path.write_text(render_markdown(report))
    return {"json": str(json_path), "markdown": str(md_path)}


def render_markdown(report: dict) -> str:
    lines = [
        f"# ASEA run report ({report['config']})",
        "",
        f"- Status: **{report['status']}**",
        f"- Issue: {report['issue']}",
        f"- Duration: {report['duration_s']} s",
        f"- Context tokens (approx): {report['context_tokens_approx']} / {report['token_budget']}",
        f"- Original repository unchanged: {report['original_repo_unchanged']}",
        f"- States: {' -> '.join(report['states'])}",
        "",
        "## Ranked symbols",
        "",
    ]
    if report["ranked_symbols"]:
        for entry in report["ranked_symbols"][:10]:
            comp = entry.get("score_components", {})
            lines.append(
                f"- `{entry['symbol_id']}` score {entry['score']} "
                f"(semantic {comp.get('semantic', 0)}, lexical {comp.get('lexical', 0)}, "
                f"structural {comp.get('structural', 0)})"
            )
    else:
        lines.append("- No retrieved symbols for this configuration.")
    root = report.get("root_cause") or {}
    lines += [
        "",
        "## Root cause",
        "",
        root.get("hypothesis", "None recorded."),
        "",
        f"Candidate symbols: {', '.join(root.get('candidate_symbols', [])) or 'none'}",
        "",
        "## Attempts",
        "",
    ]
    for attempt in report["attempts"]:
        tests = attempt.get("tests") or {}
        lines += [
            f"### Attempt {attempt['attempt']}",
            "",
            f"- Patch valid: {attempt.get('patch_valid')}",
            f"- Patch applied: {attempt.get('patch_applied')}",
            f"- Failure class: {attempt.get('failure_class')}",
            f"- Tests passed: {tests.get('passed')}",
            "",
            "```diff",
            attempt.get("diff", "").rstrip(),
            "```",
            "",
        ]
        if tests.get("output_tail"):
            lines += ["Test output tail:", "", "```", tests["output_tail"].rstrip(), "```", ""]
    lines += ["## LLM calls", ""]
    for call in report["llm_calls"]:
        lines.append(
            f"- {call['operation']}: provider {call['provider']}, model {call['model']}, "
            f"input tokens approx {call['input_tokens_approx']}, "
            f"output tokens approx {call['output_tokens_approx']}, "
            f"latency {call['latency_s']} s, prompt hash `{call['prompt_hash'][:12]}`"
        )
    lines.append("")
    return "\n".join(lines)

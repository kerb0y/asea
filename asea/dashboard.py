"""Static HTML dashboard for ASEA run reports.

Dependency-free: reads run report JSON dicts (and optionally an experiment
results dict and static-analysis findings) and renders one self-contained
HTML page. Everything from reports is HTML-escaped; report content is
untrusted input, same as repository content.
"""
from __future__ import annotations

import html
import json
from pathlib import Path


def _e(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _diff_html(diff: str) -> str:
    rows = []
    for line in (diff or "").splitlines():
        cls = ""
        if line.startswith("+") and not line.startswith("+++"):
            cls = "add"
        elif line.startswith("-") and not line.startswith("---"):
            cls = "del"
        elif line.startswith("@@"):
            cls = "hunk"
        rows.append(f'<div class="dl {cls}">{_e(line) or "&nbsp;"}</div>')
    return "".join(rows) or '<div class="dl">(no diff)</div>'


def _bar(score: float) -> str:
    pct = max(0.0, min(1.0, float(score or 0))) * 100
    return (f'<span class="bar"><span style="width:{pct:.0f}%"></span></span>'
            f'<span class="num">{float(score or 0):.3f}</span>')


def _run_section(run: dict) -> str:
    status = _e(run.get("status", "unknown"))
    states = " → ".join(_e(s) for s in run.get("states", []))
    symbols = "".join(
        f"<tr><td><code>{_e(s.get('symbol_id'))}</code></td>"
        f"<td>{_e(s.get('kind'))}</td><td>{_bar(s.get('score', 0))}</td>"
        f"<td class='muted'>{_e(json.dumps(s.get('score_components', {})))}</td></tr>"
        for s in run.get("ranked_symbols", [])[:10])
    rc = run.get("root_cause") or {}
    evidence = "".join(
        f"<li><code>{_e(ev.get('symbol_id'))}</code> "
        f"<span class='muted'>{_e(ev.get('file'))}:{_e(ev.get('start_line'))}-{_e(ev.get('end_line'))}</span></li>"
        for ev in rc.get("evidence", []))
    attempts = ""
    for att in run.get("attempts", []):
        tests = att.get("tests") or {}
        attempts += (
            f"<div class='attempt'><h4>Attempt {_e(att.get('attempt'))} "
            f"<span class='badge {'ok' if att.get('patch_applied') else 'bad'}'>"
            f"{'applied' if att.get('patch_applied') else 'not applied'}</span> "
            f"<span class='muted'>failure: {_e(att.get('failure_class') or 'none')} · "
            f"tests: {_e(tests.get('passed', '?'))}/{_e(tests.get('total', '?'))} passed</span></h4>"
            f"<div class='diff'>{_diff_html(att.get('diff', ''))}</div></div>")
    return f"""
<section class="card">
  <h2>Run {_e(run.get('config'))} <span class="badge {'ok' if status == 'verified' else 'bad'}">{status}</span></h2>
  <p class="muted">{_e(run.get('issue', ''))}</p>
  <p class="states">{states}</p>
  <p class="muted">context ≈{_e(run.get('context_tokens_approx'))} / {_e(run.get('token_budget'))} tokens ·
     duration {_e(run.get('duration_s'))}s · original repo unchanged:
     {_e(run.get('original_repo_hash_before') == run.get('original_repo_hash_after'))}</p>
  <h3>Ranked symbols</h3>
  <table><tr><th>Symbol</th><th>Kind</th><th>Score</th><th>Components</th></tr>{symbols}</table>
  <h3>Root cause</h3>
  <p>{_e(rc.get('hypothesis', ''))}</p>
  <ul>{evidence}</ul>
  <p class="muted">Uncertainty: {_e(rc.get('uncertainty', ''))}</p>
  <h3>Attempts</h3>{attempts}
</section>"""


def _experiment_section(exp: dict) -> str:
    rows = ""
    for cfg, s in sorted((exp.get("summary") or {}).items()):
        rows += (f"<tr><td>{_e(cfg)}</td><td>{_e(s.get('n'))}</td>"
                 f"<td>{_e(s.get('resolved'))} ({float(s.get('resolved_rate') or 0):.0%})</td>"
                 f"<td>{float(s.get('localization_file_mrr') or 0):.3f}</td>"
                 f"<td>{float(s.get('localization_symbol_mrr') or 0):.3f}</td>"
                 f"<td>{float(s.get('mean_attempts') or 0):.2f}</td>"
                 f"<td>${float(s.get('cost_per_attempted_usd') or 0):.4f}</td>"
                 f"<td>{_e(s.get('infrastructure_errors'))}</td></tr>")
    if not rows:
        return ""
    return f"""
<section class="card"><h2>Experiment summary</h2>
<table><tr><th>Config</th><th>n</th><th>Resolved</th><th>File MRR</th>
<th>Symbol MRR</th><th>Mean attempts</th><th>Cost / attempted</th><th>Infra errors</th></tr>
{rows}</table></section>"""


def _findings_section(findings: list) -> str:
    if not findings:
        return ""
    rows = "".join(
        f"<tr><td>{_e(f.get('rule_id') or f.get('rule'))}</td><td>{_e(f.get('severity'))}</td>"
        f"<td><code>{_e(f.get('file'))}:{_e(f.get('line'))}</code></td>"
        f"<td>{_e(f.get('message'))}</td><td>{_e(f.get('status', 'potential'))}</td></tr>"
        for f in findings)
    return f"""
<section class="card"><h2>Static analysis findings</h2>
<p class="muted">Potential until execution confirms them.</p>
<table><tr><th>Rule</th><th>Severity</th><th>Location</th><th>Message</th><th>Status</th></tr>
{rows}</table></section>"""


_CSS = """
body{font-family:system-ui,sans-serif;margin:0;background:#0f1115;color:#e6e9ef}
main{max-width:980px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:22px}h2{font-size:18px}h3{font-size:15px;margin-top:20px}
.card{background:#171b22;border:1px solid #262c38;border-radius:12px;padding:18px;margin:16px 0}
.muted{color:#98a2b3;font-size:13px}.states{font-size:13px;color:#c8d0dd}
table{width:100%;border-collapse:collapse;font-size:13px}
td,th{text-align:left;padding:6px 8px;border-bottom:1px solid #262c38;vertical-align:top}
code{font-family:ui-monospace,monospace;font-size:12px}
.badge{border-radius:999px;padding:2px 10px;font-size:12px}
.badge.ok{background:#12351f;color:#5fd68a}.badge.bad{background:#3a1a1a;color:#f08a8a}
.bar{display:inline-block;width:90px;height:8px;background:#262c38;border-radius:4px;vertical-align:middle}
.bar span{display:block;height:8px;background:#5b8def;border-radius:4px}
.num{margin-left:6px}.diff{background:#0b0e13;border-radius:8px;padding:10px;overflow-x:auto;
font-family:ui-monospace,monospace;font-size:12px;white-space:pre}
.dl.add{color:#5fd68a}.dl.del{color:#f08a8a}.dl.hunk{color:#7aa5f8}
@media(max-width:640px){table{font-size:12px}.bar{width:50px}}
"""


def render_dashboard(runs: list, experiment: dict | None = None,
                     findings: list | None = None,
                     title: str = "ASEA dashboard") -> str:
    body = "".join(_run_section(r) for r in runs)
    body += _experiment_section(experiment or {})
    body += _findings_section(findings or [])
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{_e(title)}</title><style>{_CSS}</style></head>"
            f"<body><main><h1>{_e(title)}</h1>"
            f"<p class='muted'>Generated code is never trusted until verification passes. "
            f"Static findings stay potential until execution confirms them.</p>"
            f"{body}</main></body></html>")


def load_json(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from asea.llm import MockLLM
from asea.pipeline import run_pipeline
from asea.repo_index import index_repository, repo_hash
from asea.retrieval import retrieve
from asea.sanitizer import LeakageError, sanitize_context, sanitize_text
from asea.validators import ValidationError, validate_patch, validate_root_cause

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "demo-fixture"
ISSUE = (
    "apply_discount returns the wrong price. A 10 percent discount on 200 "
    "should return 180, but the discount calculation subtracts the percent "
    "value directly from the price."
)


class TestIndexing(unittest.TestCase):
    def test_symbols_and_edges(self):
        index = index_repository(FIXTURE)
        self.assertIn("pricing/core.py:apply_discount", index.symbols)
        self.assertIn("pricing/core.py:total_with_tax", index.symbols)
        symbol = index.symbols["pricing/core.py:apply_discount"]
        self.assertEqual(symbol.kind, "function")
        self.assertGreater(symbol.end_line, symbol.start_line)
        self.assertIn("pricing/core.py:apply_discount",
                      index.call_edges["pricing/core.py:total_with_tax"])
        self.assertIn("pricing.core", index.imports["pricing/__init__.py"])


class TestRetrieval(unittest.TestCase):
    def test_hybrid_ranks_relevant_symbol_top5(self):
        index = index_repository(FIXTURE)
        result = retrieve(index, ISSUE, "B3")
        ids = [entry["symbol_id"] for entry in result["ranked_symbols"][:5]]
        self.assertIn("pricing/core.py:apply_discount", ids)
        top = result["ranked_symbols"][0]
        self.assertIn("semantic", top["score_components"])
        self.assertIn("structural", top["score_components"])

    def test_b0_has_no_symbols(self):
        index = index_repository(FIXTURE)
        result = retrieve(index, ISSUE, "B0")
        self.assertEqual(result["ranked_symbols"], [])
        self.assertIn("pricing/core.py", result["context_text"])

    def test_token_budget_cap(self):
        index = index_repository(FIXTURE)
        result = retrieve(index, ISSUE, "B3", token_budget=60)
        self.assertLessEqual(result["context_tokens_approx"], 80)


class TestValidators(unittest.TestCase):
    def test_root_cause_evidence_must_exist(self):
        index = index_repository(FIXTURE)
        bad = {"hypothesis": "x", "candidate_symbols": ["nope.py:missing"],
               "evidence": []}
        with self.assertRaises(ValidationError):
            validate_root_cause(bad, index)

    def test_patch_rejects_test_files(self):
        patch = ("diff --git a/tests/test_pricing.py b/tests/test_pricing.py\n"
                 "--- a/tests/test_pricing.py\n+++ b/tests/test_pricing.py\n"
                 "@@ -1 +1 @@\n-old\n+new\n")
        with self.assertRaises(ValidationError):
            validate_patch(patch)

    def test_patch_rejects_empty_and_escape(self):
        with self.assertRaises(ValidationError):
            validate_patch("")
        patch = ("diff --git a/../evil.py b/../evil.py\n"
                 "--- a/../evil.py\n+++ b/../evil.py\n@@ -1 +1 @@\n-old\n+new\n")
        with self.assertRaises(ValidationError):
            validate_patch(patch)

    def test_patch_rejects_oversize(self):
        body = "\n".join(f"+line {i}" for i in range(300))
        patch = ("diff --git a/pricing/core.py b/pricing/core.py\n"
                 "--- a/pricing/core.py\n+++ b/pricing/core.py\n"
                 f"@@ -1 +1,300 @@\n{body}\n")
        with self.assertRaises(ValidationError):
            validate_patch(patch)


class TestLeakageGuard(unittest.TestCase):
    def test_strips_urls(self):
        self.assertNotIn("https://", sanitize_text("see https://example.com/x now"))

    def test_rejects_forbidden_fields(self):
        with self.assertRaises(LeakageError):
            sanitize_context({"issue": "bug", "FAIL_TO_PASS": ["test_x"]})
        with self.assertRaises(LeakageError):
            sanitize_context({"issue": "hidden test_patch content"})


class TestPipeline(unittest.TestCase):
    def test_b3_verified_and_original_unchanged(self):
        before = repo_hash(FIXTURE)
        report = run_pipeline(FIXTURE, ISSUE, "B3", MockLLM())
        self.assertEqual(report["status"], "verified")
        self.assertEqual(len(report["attempts"]), 1)
        self.assertTrue(report["original_repo_unchanged"])
        self.assertEqual(before, repo_hash(FIXTURE))
        self.assertTrue(report["llm_calls"])
        self.assertEqual(report["llm_calls"][0]["provider"], "mock")

    def test_b4_revision_loop_recovers(self):
        report = run_pipeline(FIXTURE, ISSUE, "B4", MockLLM(broken_first=True))
        self.assertEqual(report["status"], "verified")
        self.assertEqual(len(report["attempts"]), 2)
        self.assertEqual(report["attempts"][0]["failure_class"], "assertion")
        self.assertTrue(report["attempts"][1]["tests"]["passed"])
        operations = [call["operation"] for call in report["llm_calls"]]
        self.assertIn("revise_patch", operations)

    def test_b1_b2_configs_run(self):
        for config in ("B1", "B2"):
            report = run_pipeline(FIXTURE, ISSUE, config, MockLLM())
            self.assertEqual(report["status"], "verified", config)


if __name__ == "__main__":
    unittest.main()


class BenchmarkLoaderTests(unittest.TestCase):
    def test_generation_view_has_no_leakage(self):
        from asea.benchmark import generation_view, gold_source_files, rank_metrics
        instance = {
            "instance_id": "example__repo-123",
            "problem_statement": "Bug at https://example.com/issue see #123 and "
                                 "0123456789abcdef0123456789abcdef01234567",
            "patch": "diff --git a/src/core.py b/src/core.py\n"
                     "--- a/src/core.py\n+++ b/src/core.py\n@@ -1 +1 @@\n-x\n+y\n",
        }
        view = generation_view(instance)
        self.assertNotIn("example__repo-123", view["issue"])
        self.assertNotIn("https://", view["issue"])
        self.assertEqual(gold_source_files(instance["patch"]), ["src/core.py"])
        metrics = rank_metrics(["a.py", "src/core.py"], ["src/core.py"])
        self.assertEqual(metrics["first_gold_rank"], 2)
        self.assertEqual(metrics["top5"], 1.0)


class StatsTests(unittest.TestCase):
    def test_paired_bootstrap_positive_diff(self):
        from asea.stats import paired_bootstrap_diff
        result = paired_bootstrap_diff([1, 1, 1, 0, 1], [0, 0, 1, 0, 0],
                                       resamples=2000, seed=1)
        self.assertAlmostEqual(result["mean_diff"], 0.6)
        self.assertGreaterEqual(result["ci_low"], 0.0)

    def test_mcnemar_exact(self):
        from asea.stats import mcnemar_exact
        result = mcnemar_exact([1, 1, 1, 1, 0], [0, 0, 0, 1, 0])
        self.assertEqual(result["discordant_a_only"], 3)
        self.assertEqual(result["discordant_b_only"], 0)
        self.assertAlmostEqual(result["p_value"], 0.25)

    def test_holm_adjust(self):
        from asea.stats import holm_adjust
        self.assertEqual(holm_adjust([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])

    def test_wilcoxon_and_kappa(self):
        from asea.stats import cohen_kappa, wilcoxon_signed_rank
        result = wilcoxon_signed_rank([5, 6, 7, 8], [1, 2, 3, 4])
        self.assertEqual(result["n_nonzero"], 4)
        self.assertLess(result["p_value"], 0.1)
        self.assertAlmostEqual(cohen_kappa(["a", "b", "a"], ["a", "b", "b"]), 0.4)


class ExperimentTests(unittest.TestCase):
    def test_summary_and_primary_comparisons(self):
        from asea.experiment import primary_comparisons, summarize
        records = []
        for i in range(10):
            for config, resolved, rr in [("B1", i < 3, 0.5), ("B3", i < 6, 0.8),
                                         ("B2", i < 2, 0.3), ("B4", i < 7, 0.8)]:
                records.append({
                    "instance_id": f"inst-{i}", "config": config,
                    "resolved": resolved, "localization_file_rr": rr,
                    "localization_symbol_rr": rr, "patch_applied": True,
                    "attempts": 2 if config == "B4" else 1,
                    "duration_s": 1.0, "cost_usd": 0.01,
                    "infrastructure_error": False,
                })
        summary = summarize(records)
        self.assertEqual(summary["B3"]["resolved_rate"], 0.6)
        self.assertAlmostEqual(summary["B3"]["cost_per_resolved_usd"], 0.1 / 6)
        comparisons = primary_comparisons(records, resamples=500)
        self.assertEqual(len(comparisons), 5)
        self.assertTrue(all("p_value_holm" in c for c in comparisons))


class GradingTests(unittest.TestCase):
    def test_plan_checkpoint_and_merge(self):
        import tempfile
        from pathlib import Path as _Path
        from asea.grading import (Checkpoint, build_grading_plan,
                                  merge_grading_into_records, plan_summary,
                                  resource_guard)
        records = [{"instance_id": "a", "config": c, "final_patch": "diff"}
                   for c in ["B1", "B3"]]
        instances = {"a": {"image": "img", "repo": "r",
                           "FAIL_TO_PASS": ["t1"], "PASS_TO_PASS": ["t2", "t3"]}}
        jobs = build_grading_plan(records, instances, "run-1")
        summary = plan_summary(jobs)
        self.assertEqual(summary["jobs"], 2)
        self.assertEqual(summary["image_loads_if_grouped"], 1)
        self.assertEqual(summary["total_pass_to_pass"], 4)
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = Checkpoint(_Path(tmp) / "checkpoint.jsonl")
            checkpoint.append({"job_id": jobs[0]["job_id"], "resolved": True})
            resumed = Checkpoint(_Path(tmp) / "checkpoint.jsonl")
            self.assertTrue(resumed.is_done(jobs[0]["job_id"]))
            self.assertFalse(resumed.is_done(jobs[1]["job_id"]))
        merged = merge_grading_into_records(records, [{
            "instance_id": "a", "config": "B1", "resolved": False,
            "valid_log": True, "fail_to_pass_passed": 1, "fail_to_pass_total": 1,
            "pass_to_pass_passed": 1, "pass_to_pass_total": 2}])
        self.assertEqual(merged[0]["grading_class"], "regression")
        self.assertIsNotNone(resource_guard(disk_free_gb=10))
        self.assertIsNone(resource_guard(disk_free_gb=100, mem_available_gib=2))


class AuditTests(unittest.TestCase):
    def test_dedupe_export_import_summary(self):
        from asea.audit import (audit_candidates, audit_summary,
                                export_audit_csv, import_audit_csv)
        patch = "diff --git a/x.py b/x.py\n@@ -1,2 +1,2 @@\n- return 1\n+ return 2\n"
        patch_alt = "diff --git a/x.py b/x.py\n@@ -9,2 +9,2 @@\n-  return 1\n+  return 2\n"
        records = [
            {"instance_id": "a", "config": "B3", "resolved": True,
             "patch_applied": True, "final_patch": patch},
            {"instance_id": "a", "config": "B4", "resolved": True,
             "patch_applied": True, "final_patch": patch_alt},
            {"instance_id": "b", "config": "B3", "resolved": False,
             "patch_applied": True, "final_patch": patch,
             "fail_to_pass_passed": 0, "fail_to_pass_total": 1},
        ]
        candidates = audit_candidates(records)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["configs"], ["B3", "B4"])
        text = export_audit_csv(candidates).replace(
            ",,,", ",correct,correct,")
        rows = import_audit_csv(text)
        summary = audit_summary(rows)
        self.assertEqual(summary["correct_rate_among_labelled"], 1.0)
        self.assertEqual(summary["cohen_kappa"], 1.0)


class PromptProviderTests(unittest.TestCase):
    CONTEXT = {"issue": "apply_discount wrong", "context_text": "pricing/core.py apply_discount"}

    def test_template_hashes_and_parsers(self):
        from asea.prompts import extract_diff, parse_root_cause_response, template_hashes
        hashes = template_hashes()
        self.assertEqual(set(hashes), {"root_cause", "generate_patch", "revise_patch"})
        self.assertTrue(all(len(h) == 64 for h in hashes.values()))
        parsed = parse_root_cause_response(
            '{"hypothesis":"h","candidate_symbols":[],"evidence":[],'
            '"alternatives":[],"uncertainty":"high","missing_information":["x"]}')
        self.assertEqual(parsed["uncertainty"], "high")
        diff = extract_diff("Here:\n```diff\ndiff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-1\n+2\n```")
        self.assertTrue(diff.startswith("diff --git"))

    def test_budget_guard_refuses_without_cap_and_over_cap(self):
        from asea.providers import AnthropicAdapter, BudgetExceeded
        with self.assertRaises(BudgetExceeded):
            AnthropicAdapter("claude-sonnet-5-5", 0, api_key="test")
        adapter = AnthropicAdapter("claude-sonnet-5-5", 0.0001, api_key="test",
                                   transport=lambda *a: (200, {}))
        with self.assertRaises(BudgetExceeded):
            adapter.generate_patch(self.CONTEXT, {})

    def test_mock_transports_all_providers(self):
        from asea.providers import AnthropicAdapter, GeminiAdapter, OpenAIAdapter
        root_cause_json = ('{"hypothesis":"h","candidate_symbols":[],"evidence":[],'
                           '"alternatives":[],"uncertainty":"high","missing_information":[]}')
        cases = [
            (AnthropicAdapter, "claude-sonnet-5-5",
             {"model": "claude-sonnet-5-5", "stop_reason": "end_turn",
              "content": [{"type": "text", "text": root_cause_json}],
              "usage": {"input_tokens": 100, "output_tokens": 50}}),
            (OpenAIAdapter, "gpt-6.2-sol",
             {"model": "gpt-6.2-sol",
              "choices": [{"message": {"content": root_cause_json},
                           "finish_reason": "stop"}],
              "usage": {"prompt_tokens": 100, "completion_tokens": 50}}),
            (GeminiAdapter, "gemini-4-hydrogen",
             {"modelVersion": "gemini-4-hydrogen",
              "candidates": [{"content": {"parts": [{"text": root_cause_json}]},
                              "finishReason": "STOP"}],
              "usageMetadata": {"promptTokenCount": 100,
                                "candidatesTokenCount": 50}}),
        ]
        for adapter_class, model, body in cases:
            adapter = adapter_class(model, 1.0, api_key="test",
                                    transport=lambda *a, b=body: (200, b),
                                    sleeper=lambda s: None)
            result = adapter.root_cause(self.CONTEXT)
            self.assertEqual(result["hypothesis"], "h")
            self.assertEqual(len(adapter.calls), 1)
            self.assertGreater(adapter.calls[0]["cost_usd"], 0)
            self.assertEqual(len(adapter.calls[0]["template_hash"]), 64)

    def test_retry_on_429_then_success(self):
        from asea.providers import OpenAIAdapter
        responses = [(429, {"error": "slow down"}),
                     (200, {"model": "gpt-6-luna",
                            "choices": [{"message": {"content":
                                "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-1\n+2\n"},
                                "finish_reason": "stop"}],
                            "usage": {"prompt_tokens": 10, "completion_tokens": 10}})]
        adapter = OpenAIAdapter("gpt-6-luna", 1.0, api_key="test",
                                transport=lambda *a: responses.pop(0),
                                sleeper=lambda s: None)
        diff = adapter.generate_patch(self.CONTEXT, {})
        self.assertIn("diff --git", diff)
        self.assertEqual(adapter.calls[0]["retries"], 1)


class ApproxTokenTests(unittest.TestCase):
    def test_conservative_for_code_and_prose(self):
        from asea.retrieval import approx_tokens
        code = "def apply_discount(price, percent):\n    return price * (1 - percent / 100)\n"
        self.assertGreater(approx_tokens(code), len(code.split()) * 2)
        prose = "the quick brown fox jumps over the lazy dog"
        self.assertGreaterEqual(approx_tokens(prose), len(prose.split()))
        self.assertEqual(approx_tokens(""), 0)


class PilotTests(unittest.TestCase):
    def test_selection_plan_summary(self):
        from asea.pilot import pilot_plan, pilot_summary, select_pilot_instances
        instances = ([{"instance_id": f"a-{i}", "repo": "a/a"} for i in range(5)]
                     + [{"instance_id": f"b-{i}", "repo": "b/b"} for i in range(5)]
                     + [{"instance_id": "c-0", "repo": "c/c"}])
        selected = select_pilot_instances(instances, 6)
        self.assertEqual([s["instance_id"] for s in selected],
                         ["a-0", "b-0", "c-0", "a-1", "b-1", "a-2"])
        plan = pilot_plan(selected)
        self.assertEqual(len(plan["models"]), 4)
        self.assertGreater(plan["expected_total_cost_usd"], 0)
        summary = pilot_summary([{
            "model": "m", "schema_valid": True, "patch_valid": True,
            "patch_applied": False, "cost_usd": 0.1, "duration_s": 2.0,
            "error": None}])
        self.assertEqual(summary["m"]["schema_valid_rate"], 1.0)
        self.assertEqual(summary["m"]["patch_apply_rate"], 0.0)


class PilotReportTests(unittest.TestCase):
    def _records(self, model, resolved_flags):
        return [{
            "instance_id": f"inst-{i}", "model": model, "provider": "test",
            "schema_valid": True, "patch_valid": True, "patch_applied": True,
            "attempts": 1, "duration_s": 1.0, "cost_usd": 0.1,
            "input_tokens_approx": 100, "output_tokens_approx": 10,
            "error": None, "final_patch": "diff",
            "resolved": flag,
            "grading_class": "resolved" if flag else "fail_to_pass_failed",
            "infrastructure_error": False,
        } for i, flag in enumerate(resolved_flags)]

    def test_comparison_and_recommendation(self):
        from asea.pilot_report import model_comparison, recommend_model
        records = (self._records("strong", [True] * 8 + [False] * 4)
                   + self._records("weak", [True] * 2 + [False] * 10))
        comparison = model_comparison(records)
        self.assertAlmostEqual(comparison["strong"]["resolved_rate"], 8 / 12)
        self.assertAlmostEqual(comparison["strong"]["cost_per_resolved_usd"], 1.2 / 8)
        model, _ = recommend_model(comparison)
        self.assertEqual(model, "strong")

    def test_close_models_inconclusive(self):
        from asea.pilot_report import model_comparison, recommend_model
        records = (self._records("a", [True] * 6 + [False] * 6)
                   + self._records("b", [True] * 5 + [False] * 7))
        model, reason = recommend_model(model_comparison(records))
        self.assertIsNone(model)
        self.assertIn("inconclusive", reason)

    def test_grading_jobs_grouped(self):
        from asea.pilot_report import (build_pilot_grading_jobs,
                                       pilot_grading_plan_summary)
        records = self._records("a", [True, False]) + self._records("b", [True, False])
        instances = {f"inst-{i}": {"image": f"img-{i}", "repo": "r",
                                   "FAIL_TO_PASS": ["t"], "PASS_TO_PASS": ["x", "y"]}
                     for i in range(2)}
        jobs = build_pilot_grading_jobs(records, instances)
        summary = pilot_grading_plan_summary(jobs)
        self.assertEqual(summary["jobs"], 4)
        self.assertEqual(summary["image_loads_if_grouped"], 2)
        self.assertEqual(summary["cost_usd"], 0.0)


class StaticAnalysisTests(unittest.TestCase):
    def test_security_and_bug_rules(self):
        from asea.static_analysis import analyze_source
        source = (
            "import os, pickle, subprocess\n"
            "API_KEY = 'sk-live-1234567890'\n"
            "def run(cmd, items=[]):\n"
            "    eval(cmd)\n"
            "    os.system(cmd)\n"
            "    data = pickle.loads(cmd)\n"
            "    subprocess.run(cmd, shell=True)\n"
            "    try:\n"
            "        pass\n"
            "    except:\n"
            "        pass\n"
        )
        rules = {f["rule"] for f in analyze_source(source, "x.py")}
        self.assertTrue({"SEC001", "SEC010", "SEC012", "SEC021",
                         "SEC030", "BUG001", "BUG002"}.issubset(rules))

    def test_sql_formatting_and_safe_yaml(self):
        from asea.static_analysis import analyze_source
        source = (
            "import yaml\n"
            "def q(cursor, name):\n"
            "    cursor.execute(f'SELECT * FROM t WHERE name = {name}')\n"
            "    return yaml.load('a: 1', Loader=yaml.SafeLoader)\n"
        )
        rules = {f["rule"] for f in analyze_source(source, "x.py")}
        self.assertIn("SEC020", rules)
        self.assertNotIn("SEC014", rules)

    def test_findings_are_potential_not_confirmed(self):
        from asea.static_analysis import analyze_source
        findings = analyze_source("eval('1')\n", "x.py")
        self.assertEqual(findings[0]["evidence_label"], "potential")


class DashboardTests(unittest.TestCase):
    def test_dashboard_escapes_and_renders(self):
        from asea.dashboard import render_dashboard
        run = {
            "config": "B4", "status": "verified", "states": ["imported", "verified"],
            "issue": "<script>alert(1)</script>",
            "ranked_symbols": [{"symbol_id": "a.py:f", "kind": "function", "score": 0.5,
                                "score_components": {"semantic": 0.5}}],
            "root_cause": {"hypothesis": "h", "evidence": [], "uncertainty": "low"},
            "attempts": [{"attempt": 1, "diff": "-old\n+new", "patch_applied": True,
                          "failure_class": None, "tests": {"passed": 3, "total": 3}}],
            "context_tokens_approx": 100, "token_budget": 24000, "duration_s": 0.1,
            "original_repo_hash_before": "x", "original_repo_hash_after": "x",
        }
        page = render_dashboard([run], {"summary": {"B4": {"n": 1, "resolved": 1,
                                "resolved_rate": 1.0}}}, [])
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("Experiment summary", page)
        self.assertIn('class="dl add"', page)


class CliTests(unittest.TestCase):
    def test_cli_end_to_end_and_apply_guard(self):
        import shutil, subprocess, sys, tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            shutil.copytree(root / "demo-fixture", repo)
            issue = ("apply_discount returns the wrong price. A 10 percent "
                     "discount on 200 should return 180.")
            base = [sys.executable, str(root / "asea_cli.py"), str(repo),
                    "--issue", issue, "--config", "B4", "--broken-first",
                    "--static", "--dashboard", "--out", str(Path(tmp) / "out")]
            proc = subprocess.run(base, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("status=verified", proc.stdout)
            self.assertTrue((Path(tmp) / "out" / "dashboard.html").exists())
            # original untouched without --apply
            self.assertIn("return price - percent\n",
                          (repo / "pricing" / "core.py").read_text())
            # --apply without approval is refused
            proc = subprocess.run(base + ["--apply"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)


class StorageTests(unittest.TestCase):
    def test_store_list_summary_and_audit(self):
        import tempfile
        from pathlib import Path
        from asea.storage import (connect, get_run, list_runs, store_audit_label,
                                  store_run, summary)
        report = {"config": "B4", "status": "verified", "issue": "x",
                  "duration_s": 0.2, "context_tokens_approx": 100,
                  "token_budget": 24000, "original_repo_hash_before": "a",
                  "original_repo_hash_after": "a",
                  "attempts": [{"attempt": 1, "diff": "-a\n+b", "patch_valid": True,
                                "patch_applied": True, "failure_class": None,
                                "tests": {"passed": 3, "total": 3}}],
                  "llm_calls": [{"provider": "mock", "model": "m",
                                 "operation": "root_cause",
                                 "input_tokens_approx": 10,
                                 "output_tokens_approx": 5,
                                 "latency_s": 0.01, "cost_usd": 0.0}]}
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "asea.db")
            rid = store_run(conn, report)
            self.assertEqual(store_run(conn, report), rid)  # idempotent
            self.assertEqual(len(list_runs(conn)), 1)
            self.assertEqual(get_run(conn, rid)["status"], "verified")
            store_audit_label(conn, "inst-1", "-a\n+b", "reviewer-1", "correct")
            s = summary(conn)
            self.assertEqual(s["runs"][0]["n"], 1)
            self.assertEqual(s["audit_labels"][0]["label"], "correct")


class StorageDashboardAuditTests(unittest.TestCase):
    def test_dashboard_from_db_and_audit_csv_roundtrip(self):
        import tempfile
        from pathlib import Path
        from asea.dashboard import render_dashboard
        from asea.storage import (all_runs, connect, export_audit_csv,
                                  import_audit_csv, store_audit_label, store_run)
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "a.db")
            store_run(conn, {"config": "B3", "status": "verified", "issue": "x",
                             "attempts": [], "llm_calls": []})
            self.assertIn("Run B3", render_dashboard(all_runs(conn)))
            store_audit_label(conn, "i1", "diff", "r1", "uncertain", "cek lagi")
            csv_path = Path(tmp) / "audit.csv"
            self.assertEqual(export_audit_csv(conn, csv_path), 1)
            conn2 = connect(Path(tmp) / "b.db")
            self.assertEqual(import_audit_csv(conn2, csv_path), 1)

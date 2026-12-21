"""Deterministic ASEA pipeline with three LLM decision points.

States: imported, indexed, localized, analyzed, patch_proposed, verifying,
revising, verified, failed, needs_human.
"""
import shutil
import sys
import time
from pathlib import Path

from .repo_index import index_repository, repo_hash
from .retrieval import retrieve
from .sanitizer import sanitize_context, sanitize_text
from .validators import ValidationError, validate_patch, validate_root_cause
from .verification import apply_patch, make_working_copy, run_tests

DEFAULT_TEST_COMMAND = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]


def run_pipeline(repo_root, issue: str, config: str, llm,
                 test_command=None, token_budget: int = 24000,
                 test_timeout_s: int = 120) -> dict:
    started = time.time()
    repo_root = Path(repo_root).resolve()
    config = config.upper()
    test_command = test_command or DEFAULT_TEST_COMMAND
    original_hash_before = repo_hash(repo_root)
    states = ["imported"]

    index = index_repository(repo_root)
    states.append("indexed")

    clean_issue = sanitize_text(issue)
    retrieval = retrieve(index, clean_issue, config, token_budget=token_budget)
    states.append("localized")

    context = sanitize_context({
        "issue": clean_issue,
        "config": config,
        "ranked_symbols": retrieval["ranked_symbols"],
        "ranked_files": retrieval["ranked_files"],
        "context_text": retrieval["context_text"],
    })

    root_cause = llm.root_cause(context)
    try:
        validate_root_cause(root_cause, index)
    except ValidationError as exc:
        return _report(config, clean_issue, retrieval, root_cause, [], llm,
                       "needs_human", states + ["needs_human"], started,
                       original_hash_before, repo_hash(repo_root), error=str(exc))
    states.append("analyzed")

    max_attempts = 3 if config == "B4" else 1
    attempts = []
    patch = None
    failure = None
    final_status = "failed"
    for attempt_no in range(1, max_attempts + 1):
        if attempt_no == 1:
            patch = llm.generate_patch(context, root_cause)
        else:
            states.append("revising")
            patch = llm.revise_patch(context, root_cause, patch, failure)
        states.append("patch_proposed")
        attempt = {"attempt": attempt_no, "diff": patch}
        try:
            attempt["files_changed"] = validate_patch(patch)
        except ValidationError as exc:
            attempt.update({"patch_valid": False, "error": str(exc),
                            "tests": None, "failure_class": "invalid_patch"})
            attempts.append(attempt)
            failure = {"failure_class": "invalid_patch", "output_tail": str(exc)}
            continue
        attempt["patch_valid"] = True
        states.append("verifying")
        workdir = make_working_copy(repo_root)
        try:
            applied = apply_patch(workdir, patch)
            attempt["patch_applied"] = applied["applied"]
            if not applied["applied"]:
                attempt.update({"tests": None, "failure_class": "patch_apply",
                                "apply_output": applied["output"]})
                failure = {"failure_class": "patch_apply", "output_tail": applied["output"]}
            else:
                tests = run_tests(workdir, test_command, timeout_s=test_timeout_s)
                attempt["tests"] = tests
                attempt["failure_class"] = tests["failure_class"]
                failure = {"failure_class": tests["failure_class"],
                           "output_tail": tests["output_tail"]}
                if tests["passed"]:
                    final_status = "verified"
                    attempts.append(attempt)
                    break
        finally:
            shutil.rmtree(workdir.parent, ignore_errors=True)
        attempts.append(attempt)

    if final_status != "verified":
        final_status = "failed" if attempts else "needs_human"
    states.append(final_status)
    original_hash_after = repo_hash(repo_root)
    assert original_hash_before == original_hash_after, "original repository was modified"
    return _report(config, clean_issue, retrieval, root_cause, attempts, llm,
                   final_status, states, started, original_hash_before,
                   original_hash_after)


def _report(config, issue, retrieval, root_cause, attempts, llm, status,
            states, started, hash_before, hash_after, error=None) -> dict:
    return {
        "config": config,
        "issue": issue,
        "status": status,
        "states": states,
        "ranked_files": retrieval["ranked_files"],
        "ranked_symbols": retrieval["ranked_symbols"],
        "context_tokens_approx": retrieval["context_tokens_approx"],
        "token_budget": retrieval["token_budget"],
        "root_cause": root_cause,
        "attempts": attempts,
        "llm_calls": list(getattr(llm, "calls", [])),
        "duration_s": round(time.time() - started, 3),
        "original_repo_hash_before": hash_before,
        "original_repo_hash_after": hash_after,
        "original_repo_unchanged": hash_before == hash_after,
        "error": error,
    }

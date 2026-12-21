"""Benchmark instance loading with generation and grading views separated.

The generation view contains only a random internal id and a sanitized issue.
Gold patch, test patch, and test lists stay in the grading view and are never
passed to retrieval or generation. The leakage guard asserts this boundary.
"""
import hashlib
import json
import re

from .sanitizer import sanitize_text, assert_no_leakage

PR_REF_RE = re.compile(r"#\d{2,}\b")
COMMIT_RE = re.compile(r"\b[0-9a-f]{40}\b")


def load_instances(path):
    instances = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                instances.append(json.loads(line))
    return instances


def generation_view(instance):
    internal_id = hashlib.sha256(
        ("asea-dev:" + instance["instance_id"]).encode()).hexdigest()[:16]
    issue = sanitize_text(instance["problem_statement"])
    issue = COMMIT_RE.sub("[commit removed]", issue)
    issue = PR_REF_RE.sub("[reference removed]", issue)
    view = {"internal_id": internal_id, "issue": issue}
    assert_no_leakage(view)
    if instance["instance_id"] in issue:
        raise ValueError("instance id leaked into sanitized issue")
    return view


def gold_files(patch):
    files = []
    for match in re.finditer(r"^diff --git a/(\S+) b/(\S+)", patch or "", re.M):
        path = match.group(2)
        if path not in files:
            files.append(path)
    return files


def gold_hunks(patch):
    """Return list of (file, old_start, old_count) from unified diff hunks."""
    hunks = []
    current = None
    for line in (patch or "").splitlines():
        header = re.match(r"^diff --git a/(\S+) b/(\S+)", line)
        if header:
            current = header.group(2)
            continue
        hunk = re.match(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", line)
        if hunk and current:
            hunks.append((current, int(hunk.group(1)), int(hunk.group(2) or 1)))
    return hunks


def is_test_path(path):
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    return ("tests" in parts or "test" in parts
            or name.startswith("test_") or name.endswith("_test.py")
            or name == "conftest.py")


def gold_source_files(patch):
    return [f for f in gold_files(patch) if f.endswith(".py") and not is_test_path(f)]


def gold_symbols(index, patch):
    """Symbols in the base snapshot whose line range overlaps a gold hunk."""
    found = []
    for file, start, count in gold_hunks(patch):
        if not file.endswith(".py") or is_test_path(file):
            continue
        end = start + max(count, 1) - 1
        candidates = [s for s in index.symbols.values()
                      if s.file == file and s.kind != "module"
                      and s.start_line <= end and start <= s.end_line]
        if candidates:
            # Prefer the smallest enclosing symbol.
            best = min(candidates, key=lambda s: s.end_line - s.start_line)
            if best.symbol_id not in found:
                found.append(best.symbol_id)
    return found


def rank_metrics(ranked, gold):
    """Top-1, Top-5, and reciprocal rank of the first gold item."""
    if not gold:
        return None
    gold_set = set(gold)
    first_rank = None
    for position, item in enumerate(ranked, start=1):
        if item in gold_set:
            first_rank = position
            break
    return {
        "top1": 1.0 if first_rank == 1 else 0.0,
        "top5": 1.0 if first_rank is not None and first_rank <= 5 else 0.0,
        "reciprocal_rank": 1.0 / first_rank if first_rank else 0.0,
        "first_gold_rank": first_rank,
    }

"""Leakage guard: strip URLs and reject hidden benchmark fields."""
import re

FORBIDDEN_KEYS = {
    "gold_patch", "gold patch", "test_patch", "test patch",
    "fail_to_pass", "pass_to_pass", "hints_text", "instance_id",
    "eval_script", "problem_statement_url", "pull_request_url",
}
FORBIDDEN_STRINGS = ("FAIL_TO_PASS", "PASS_TO_PASS", "test_patch", "gold_patch")
URL_RE = re.compile(r"https?://\S+|www\.\S+")


class LeakageError(ValueError):
    pass


def sanitize_text(text: str) -> str:
    return URL_RE.sub("[url removed]", text or "")


def assert_no_leakage(obj, path="context") -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).strip().lower() in FORBIDDEN_KEYS:
                raise LeakageError(f"forbidden field at {path}.{key}")
            assert_no_leakage(value, f"{path}.{key}")
    elif isinstance(obj, (list, tuple)):
        for i, value in enumerate(obj):
            assert_no_leakage(value, f"{path}[{i}]")
    elif isinstance(obj, str):
        for marker in FORBIDDEN_STRINGS:
            if marker in obj:
                raise LeakageError(f"forbidden marker {marker} at {path}")


def sanitize_context(context: dict) -> dict:
    assert_no_leakage(context)
    clean = {}
    for key, value in context.items():
        if isinstance(value, str):
            clean[key] = sanitize_text(value)
        elif isinstance(value, list):
            clean[key] = [sanitize_text(v) if isinstance(v, str) else v for v in value]
        else:
            clean[key] = value
    assert_no_leakage(clean)
    return clean

"""Deterministic validators for root-cause evidence and patches."""
import re

MAX_CHANGED_LINES = 200
MAX_FILES = 10


class ValidationError(ValueError):
    pass


def validate_root_cause(root_cause: dict, index) -> None:
    if not isinstance(root_cause, dict):
        raise ValidationError("root cause must be a dict")
    for field in ("hypothesis", "candidate_symbols", "evidence"):
        if field not in root_cause:
            raise ValidationError(f"root cause missing field {field}")
    for symbol_id in root_cause.get("candidate_symbols", []):
        if symbol_id not in index.symbols:
            raise ValidationError(f"candidate symbol does not exist: {symbol_id}")
    for ref in root_cause.get("evidence", []):
        symbol_id = ref.get("symbol_id")
        if symbol_id not in index.symbols:
            raise ValidationError(f"evidence symbol does not exist: {symbol_id}")
        symbol = index.symbols[symbol_id]
        if ref.get("file") != symbol.file:
            raise ValidationError(f"evidence file mismatch for {symbol_id}")
        if not (symbol.start_line <= ref.get("start_line", -1) <= ref.get("end_line", -1) <= symbol.end_line):
            raise ValidationError(f"evidence line range outside symbol {symbol_id}")


def patch_files(patch: str) -> list:
    files = []
    for line in patch.splitlines():
        match = re.match(r"^\+\+\+ b/(.+)$", line)
        if match:
            files.append(match.group(1).strip())
    return files


def _is_test_path(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    return (
        "tests" in parts or "test" in parts
        or name.startswith("test_") or name.endswith("_test.py")
        or name == "conftest.py"
    )


def validate_patch(patch: str, max_changed_lines: int = MAX_CHANGED_LINES,
                   max_files: int = MAX_FILES) -> list:
    if not patch or not patch.strip():
        raise ValidationError("empty patch")
    files = patch_files(patch)
    if not files:
        raise ValidationError("patch has no target files")
    if len(files) > max_files:
        raise ValidationError(f"patch touches {len(files)} files, limit is {max_files}")
    for path in files:
        if path.startswith("/") or path.startswith("../") or "/../" in path or path == "..":
            raise ValidationError(f"patch path escapes repository: {path}")
        if _is_test_path(path):
            raise ValidationError(f"patch modifies test file: {path}")
    changed = sum(
        1 for line in patch.splitlines()
        if (line.startswith("+") and not line.startswith("+++"))
        or (line.startswith("-") and not line.startswith("---"))
    )
    if changed > max_changed_lines:
        raise ValidationError(f"patch changes {changed} lines, limit is {max_changed_lines}")
    return files

"""Disposable working copy, patch application, and test verification.

The original repository is never modified. Tests run in a copied tree with a
timeout. This is a mock-pipeline verifier, not a production sandbox: it does
not provide network or filesystem isolation for untrusted code.
"""
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


def classify_failure(output: str, returncode: int, timed_out: bool = False) -> str:
    if timed_out:
        return "timeout"
    if returncode == 0:
        return "none"
    text = output or ""
    if "SyntaxError" in text or "IndentationError" in text:
        return "syntax"
    if "ImportError" in text or "ModuleNotFoundError" in text:
        return "import"
    if "AssertionError" in text or "FAIL:" in text or "FAILED" in text:
        return "assertion"
    return "other"


def make_working_copy(repo_root) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="asea-work-"))
    work = tmp / "repo"
    shutil.copytree(
        repo_root, work,
        ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "*.pyc"),
    )
    return work


def apply_patch(workdir: Path, patch: str) -> dict:
    patch_file = workdir / ".asea.patch"
    patch_file.write_text(patch)
    try:
        check = subprocess.run(
            ["git", "apply", "--check", str(patch_file)],
            cwd=workdir, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=30,
        )
        if check.returncode != 0:
            return {"applied": False, "output": check.stdout[-2000:]}
        applied = subprocess.run(
            ["git", "apply", str(patch_file)],
            cwd=workdir, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=30,
        )
        return {"applied": applied.returncode == 0, "output": applied.stdout[-2000:]}
    finally:
        patch_file.unlink(missing_ok=True)


def run_tests(workdir: Path, test_command: list, timeout_s: int = 120) -> dict:
    started = time.time()
    try:
        proc = subprocess.run(
            test_command, cwd=workdir, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout_s,
        )
        output = proc.stdout
        return {
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "duration_s": round(time.time() - started, 3),
            "failure_class": classify_failure(output, proc.returncode),
            "output_tail": output[-4000:],
        }
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return {
            "passed": False, "returncode": None,
            "duration_s": round(time.time() - started, 3),
            "failure_class": "timeout", "output_tail": output[-4000:],
        }

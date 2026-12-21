"""Static analysis and security checks. Standard library AST only, no cost.

Findings are labelled potential unless execution evidence confirms them.
This module never claims a defect is confirmed from static evidence alone,
and it never executes repository code.
"""
import ast
import re
from pathlib import Path

DANGEROUS_CALLS = {
    "eval": ("SEC001", "high", "eval executes arbitrary code"),
    "exec": ("SEC002", "high", "exec executes arbitrary code"),
    "compile": ("SEC003", "medium", "compile can prepare arbitrary code for execution"),
    "__import__": ("SEC004", "medium", "dynamic import can load untrusted modules"),
    "input": ("SEC005", "low", "input reads untrusted data, validate before use"),
}
DANGEROUS_ATTRS = {
    ("os", "system"): ("SEC010", "high", "os.system runs shell commands"),
    ("os", "popen"): ("SEC011", "high", "os.popen runs shell commands"),
    ("pickle", "load"): ("SEC012", "high", "pickle deserialization can execute code"),
    ("pickle", "loads"): ("SEC012", "high", "pickle deserialization can execute code"),
    ("marshal", "loads"): ("SEC013", "high", "marshal deserialization is unsafe for untrusted data"),
    ("yaml", "load"): ("SEC014", "medium", "yaml.load without SafeLoader can construct arbitrary objects"),
    ("hashlib", "md5"): ("SEC015", "medium", "MD5 is a weak hash"),
    ("hashlib", "sha1"): ("SEC016", "medium", "SHA1 is a weak hash"),
    ("random", "random"): ("SEC017", "low", "random module is not suitable for security tokens"),
    ("tempfile", "mktemp"): ("SEC018", "medium", "mktemp is race-prone, use mkstemp"),
}
SECRET_NAME = re.compile(r"(api[_-]?key|secret|password|passwd|token|private[_-]?key)", re.I)
SQL_KEYWORDS = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|DROP|WHERE)\b", re.I)


def _finding(rule, severity, message, file, line, symbol=None):
    return {"rule": rule, "severity": severity, "message": message,
            "file": file, "line": line, "symbol": symbol,
            "evidence_label": "potential"}


class _Visitor(ast.NodeVisitor):
    def __init__(self, file):
        self.file = file
        self.findings = []
        self.symbol_stack = []

    @property
    def symbol(self):
        return ".".join(self.symbol_stack) or None

    def visit_ClassDef(self, node):
        self.symbol_stack.append(node.name)
        self.generic_visit(node)
        self.symbol_stack.pop()

    def visit_FunctionDef(self, node):
        for default in node.args.defaults:
            if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                self.findings.append(_finding(
                    "BUG001", "medium",
                    "mutable default argument is shared across calls",
                    self.file, node.lineno, self.symbol))
        self.symbol_stack.append(node.name)
        self.generic_visit(node)
        self.symbol_stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node):
        func = node.func
        if isinstance(func, ast.Name) and func.id in DANGEROUS_CALLS:
            rule, severity, message = DANGEROUS_CALLS[func.id]
            self.findings.append(_finding(rule, severity, message,
                                          self.file, node.lineno, self.symbol))
        if isinstance(func, ast.Attribute):
            base = func.value.id if isinstance(func.value, ast.Name) else None
            key = (base, func.attr)
            if key in DANGEROUS_ATTRS:
                rule, severity, message = DANGEROUS_ATTRS[key]
                self.findings.append(_finding(rule, severity, message,
                                              self.file, node.lineno, self.symbol))
            if func.attr in ("execute", "executemany") and node.args:
                arg = node.args[0]
                if isinstance(arg, (ast.JoinedStr, ast.BinOp)) or (
                        isinstance(arg, ast.Call)
                        and isinstance(arg.func, ast.Attribute)
                        and arg.func.attr == "format"):
                    self.findings.append(_finding(
                        "SEC020", "high",
                        "SQL query built by string formatting, use parameters",
                        self.file, node.lineno, self.symbol))
            if base == "subprocess" or func.attr in ("run", "Popen", "call", "check_output"):
                for keyword in node.keywords:
                    if keyword.arg == "shell" and isinstance(keyword.value, ast.Constant) \
                            and keyword.value.value is True:
                        self.findings.append(_finding(
                            "SEC021", "high", "subprocess with shell=True",
                            self.file, node.lineno, self.symbol))
            if func.attr == "load" and base == "yaml":
                has_safe = any(k.arg == "Loader" for k in node.keywords) or len(node.args) > 1
                if has_safe:
                    self.findings = [f for f in self.findings
                                     if not (f["rule"] == "SEC014" and f["line"] == node.lineno)]
        self.generic_visit(node)

    def visit_Assign(self, node):
        for target in node.targets:
            name = target.id if isinstance(target, ast.Name) else (
                target.attr if isinstance(target, ast.Attribute) else None)
            if name and SECRET_NAME.search(name) and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str) and len(node.value.value) >= 8:
                self.findings.append(_finding(
                    "SEC030", "high",
                    f"possible hardcoded secret in variable {name}",
                    self.file, node.lineno, self.symbol))
        self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        if node.type is None:
            self.findings.append(_finding(
                "BUG002", "medium", "bare except hides unexpected errors",
                self.file, node.lineno, self.symbol))
        self.generic_visit(node)

    def visit_Assert(self, node):
        self.findings.append(_finding(
            "BUG003", "low", "assert can be disabled with optimized bytecode",
            self.file, node.lineno, self.symbol))
        self.generic_visit(node)

    def visit_Compare(self, node):
        for op, comparator in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comparator, ast.Constant) \
                    and comparator.value is None:
                self.findings.append(_finding(
                    "BUG004", "low", "compare to None with is or is not",
                    self.file, node.lineno, self.symbol))
        self.generic_visit(node)


def analyze_source(source, file="<memory>"):
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [_finding("BUG000", "high", f"syntax error: {exc.msg}",
                         file, exc.lineno or 1)]
    visitor = _Visitor(file)
    visitor.visit(tree)
    return visitor.findings


def analyze_repository(repo_root, include_tests=False):
    repo_root = Path(repo_root)
    findings = []
    files_scanned = 0
    for path in sorted(repo_root.rglob("*.py")):
        relative = path.relative_to(repo_root).as_posix()
        if not include_tests and ("tests/" in relative or relative.startswith("test_")
                                  or "/test_" in relative):
            continue
        if any(part in (".venv", "venv", "__pycache__", ".git")
               for part in path.parts):
            continue
        files_scanned += 1
        findings.extend(analyze_source(
            path.read_text(encoding="utf-8", errors="ignore"), relative))
    severity_counts = {}
    for finding in findings:
        severity_counts[finding["severity"]] = severity_counts.get(finding["severity"], 0) + 1
    return {"files_scanned": files_scanned, "findings": findings,
            "severity_counts": severity_counts,
            "evidence_policy": "static findings are potential until execution confirms them"}

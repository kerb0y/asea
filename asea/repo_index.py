"""Repository intelligence: AST symbol index with imports and call edges."""
import ast
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".tox", "build", "dist"}


@dataclass
class Symbol:
    symbol_id: str
    name: str
    qualname: str
    kind: str  # module, class, function, method
    file: str
    start_line: int
    end_line: int
    source: str
    docstring: str = ""
    parent: str = ""
    calls: list = field(default_factory=list)

    def to_dict(self):
        return {
            "symbol_id": self.symbol_id, "name": self.name, "qualname": self.qualname,
            "kind": self.kind, "file": self.file, "start_line": self.start_line,
            "end_line": self.end_line, "parent": self.parent, "calls": list(self.calls),
        }


@dataclass
class RepoIndex:
    root: Path
    symbols: dict = field(default_factory=dict)
    files: list = field(default_factory=list)
    imports: dict = field(default_factory=dict)      # file -> [imported module names]
    call_edges: dict = field(default_factory=dict)   # symbol_id -> [callee symbol_id]
    callers: dict = field(default_factory=dict)      # symbol_id -> [caller symbol_id]
    parse_errors: list = field(default_factory=list)

    def tree_text(self) -> str:
        return "\n".join(self.files)

    def by_name(self, name: str):
        return [s for s in self.symbols.values() if s.name == name]


def _call_names(node) -> list:
    names = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Name):
                names.append(func.id)
            elif isinstance(func, ast.Attribute):
                names.append(func.attr)
    return sorted(set(names))


def index_repository(root) -> RepoIndex:
    root = Path(root).resolve()
    index = RepoIndex(root=root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            rel = str(path.relative_to(root))
            index.files.append(rel)
            if not filename.endswith(".py"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            try:
                tree = ast.parse(text)
            except SyntaxError as exc:
                index.parse_errors.append(f"{rel}: {exc}")
                continue
            module_name = rel[:-3].replace("/", ".").removesuffix(".__init__")
            imports = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.extend(a.name for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imports.append(node.module)
            index.imports[rel] = sorted(set(imports))

            def add(node, qualname, kind, parent=""):
                start = getattr(node, "lineno", 1)
                end = getattr(node, "end_lineno", start)
                symbol = Symbol(
                    symbol_id=f"{rel}:{qualname}",
                    name=qualname.rsplit(".", 1)[-1],
                    qualname=qualname, kind=kind, file=rel,
                    start_line=start, end_line=end,
                    source="\n".join(lines[start - 1:end]),
                    docstring=ast.get_docstring(node) or "",
                    parent=parent,
                    calls=_call_names(node) if kind != "module" else [],
                )
                index.symbols[symbol.symbol_id] = symbol
                return symbol

            add(tree, module_name, "module")

            def visit(node, prefix, parent_id):
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, ast.ClassDef):
                        qual = f"{prefix}.{child.name}" if prefix else child.name
                        sym = add(child, qual, "class", parent_id)
                        visit(child, qual, sym.symbol_id)
                    elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        qual = f"{prefix}.{child.name}" if prefix else child.name
                        kind = "method" if parent_id and index.symbols[parent_id].kind == "class" else "function"
                        sym = add(child, qual, kind, parent_id)
                        visit(child, qual, sym.symbol_id)
                    else:
                        visit(child, prefix, parent_id)

            visit(tree, "", f"{rel}:{module_name}")

    # Resolve name-based call edges, preferring same-file definitions.
    by_name = {}
    for candidate in index.symbols.values():
        by_name.setdefault(candidate.name, []).append(candidate)
    for symbol in index.symbols.values():
        callees = []
        for name in symbol.calls:
            candidates = by_name.get(name, [])
            same_file = [c for c in candidates if c.file == symbol.file]
            chosen = same_file or candidates
            for cand in chosen:
                if cand.symbol_id != symbol.symbol_id and cand.symbol_id not in callees:
                    callees.append(cand.symbol_id)
        index.call_edges[symbol.symbol_id] = callees
        for callee in callees:
            index.callers.setdefault(callee, []).append(symbol.symbol_id)
    return index


def repo_hash(root) -> str:
    root = Path(root).resolve()
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            digest.update(str(path.relative_to(root)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()

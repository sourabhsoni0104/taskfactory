"""AST-based map of the target package: public API summaries and verbatim excerpts."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Symbol:
    qualname: str      # e.g. "Option.get_help_extra"
    file: str          # repo-relative path
    start: int         # 1-based, includes decorators
    end: int
    kind: str          # class | function | method
    signature: str
    doc: str


def _signature(node: ast.AST) -> str:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        try:
            args = ast.unparse(node.args)
        except Exception:
            args = "..."
        ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
        return f"def {node.name}({args}){ret}"
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    return ""


def _first_line(doc: str | None) -> str:
    if not doc:
        return ""
    return doc.strip().split("\n\n")[0].replace("\n", " ")[:220]


class RepoMap:
    def __init__(self, root: Path, source_dir: str):
        self.root = Path(root)
        self.source_dir = source_dir
        self.symbols: dict[str, list[Symbol]] = {}
        self.files: dict[str, str] = {}
        for path in sorted((self.root / source_dir).rglob("*.py")):
            rel = path.relative_to(self.root).as_posix()
            text = path.read_text()
            self.files[rel] = text
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            for node in tree.body:
                self._add(rel, node, prefix="")

    def _add(self, rel: str, node: ast.AST, prefix: str) -> None:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        kind = "class" if isinstance(node, ast.ClassDef) else ("method" if prefix else "function")
        sym = Symbol(prefix + node.name, rel, start, node.end_lineno or node.lineno, kind,
                     _signature(node), _first_line(ast.get_docstring(node)))
        self.symbols.setdefault(sym.qualname, []).append(sym)
        if isinstance(node, ast.ClassDef):
            for child in node.body:
                self._add(rel, child, prefix=f"{node.name}.")

    # ---------------------------------------------------------------- queries
    def module_names(self) -> list[str]:
        return list(self.files)

    def public_exports(self) -> list[str]:
        init = self.files.get(f"{self.source_dir}/__init__.py", "")
        names = []
        for line in init.splitlines():
            if line.startswith("from ") and " as " in line:
                names.append(line.rsplit(" as ", 1)[1].strip())
        return names

    def outline(self, rel: str, max_chars: int = 9000, include_private: bool = False) -> str:
        """Class/function signatures with one-line docs for one module."""
        out = [f"# {rel}"]
        for syms in self.symbols.values():
            for s in syms:
                if s.file != rel:
                    continue
                name = s.qualname.split(".")[-1]
                if not include_private and name.startswith("_") and name != "__init__":
                    continue
                indent = "    " if s.kind == "method" else ""
                line = f"{indent}{s.signature}  [L{s.start}-{s.end}]"
                if s.doc:
                    line += f"  # {s.doc[:120]}"
                out.append(line)
        text = "\n".join(out)
        return text if len(text) <= max_chars else text[:max_chars] + "\n# ... (truncated)"

    def find(self, name: str) -> list[Symbol]:
        name = name.strip()
        if "::" in name:
            name = name.split("::", 1)[1]
        if ":" in name:
            name = name.split(":", 1)[1]
        name = name.removeprefix("click.")
        if name in self.symbols:
            return self.symbols[name]
        tail = name.split(".")[-1]
        hits = [s for syms in self.symbols.values() for s in syms if s.qualname.split(".")[-1] == tail]
        return hits[:3]

    def excerpt(self, sym: Symbol, context: int = 2) -> str:
        lines = self.files[sym.file].splitlines()
        a = max(0, sym.start - 1 - context)
        b = min(len(lines), sym.end + context)
        return "\n".join(lines[a:b])

    def excerpts_for(self, names: list[str], budget_chars: int = 60000) -> str:
        """Verbatim source for the named symbols, merged per file, within a size budget."""
        spans: dict[str, list[tuple[int, int]]] = {}
        for n in names:
            for s in self.find(n):
                size = s.end - s.start
                # very large classes: keep only the header up to the first method plus __init__
                if s.kind == "class" and size > 400:
                    spans.setdefault(s.file, []).append((s.start, min(s.end, s.start + 60)))
                    for sub in self.symbols.get(f"{s.qualname}.__init__", []):
                        spans[s.file].append((sub.start, sub.end))
                else:
                    spans.setdefault(s.file, []).append((s.start, s.end))
        chunks = []
        used = 0
        for rel, ranges in spans.items():
            ranges.sort()
            merged: list[list[int]] = []
            for a, b in ranges:
                if merged and a <= merged[-1][1] + 3:
                    merged[-1][1] = max(merged[-1][1], b)
                else:
                    merged.append([a, b])
            lines = self.files[rel].splitlines()
            # imports / module header help the model write valid edits
            header_end = 0
            for i, line in enumerate(lines[:120]):
                if line.startswith(("import ", "from ")):
                    header_end = i + 1
            parts = [f"===== FILE: {rel} (lines 1-{header_end}) =====", "\n".join(lines[:header_end])]
            for a, b in merged:
                parts.append(f"===== FILE: {rel} (lines {a}-{b}) =====")
                parts.append("\n".join(lines[a - 1 : b]))
            chunk = "\n".join(parts)
            if used + len(chunk) > budget_chars:
                chunk = chunk[: max(0, budget_chars - used)]
            chunks.append(chunk)
            used += len(chunk)
            if used >= budget_chars:
                break
        return "\n\n".join(chunks)

"""Mutation testing of a reference solution against its feature tests.

Only code the solution adds or changes is mutated. A mutant is *killed* when at
least one fail_to_pass test stops passing (or the run errors or times out). The
score shows how much of the new behaviour the hidden tests actually pin down.
"""

from __future__ import annotations

import ast
import copy
import random
import re
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .runner import PASSING, prepare, run_pytest

_CMP_SWAP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE,
             ast.LtE: ast.Gt, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
_BIN_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv, ast.Div: ast.Mult,
             ast.FloorDiv: ast.Mult, ast.Mod: ast.FloorDiv}


@dataclass
class Mutant:
    file: str
    line: int
    op: str
    detail: str
    source: str
    killed: bool | None = None
    reason: str = ""

    def as_dict(self) -> dict:
        return {"file": self.file, "line": self.line, "op": self.op, "detail": self.detail,
                "killed": self.killed, "reason": self.reason}


def added_lines(patch: str) -> dict[str, set[int]]:
    """Map file -> new-file line numbers that the patch adds."""
    out: dict[str, set[int]] = {}
    cur = None
    new_ln = 0
    for line in patch.splitlines():
        if line.startswith("+++ "):
            path = line[4:].strip()
            cur = path[2:] if path.startswith("b/") else (None if path == "/dev/null" else path)
            if cur:
                out.setdefault(cur, set())
            continue
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if m:
            new_ln = int(m.group(1))
            continue
        if cur is None or line.startswith("--- "):
            continue
        if line.startswith("+"):
            out[cur].add(new_ln)
            new_ln += 1
        elif line.startswith("-"):
            continue
        elif line.startswith("\\"):
            continue
        else:
            new_ln += 1
    return out


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def generate(path: str, text: str, lines: set[int]) -> list[Mutant]:
    tree = ast.parse(text)
    docs = _docstring_nodes(tree)
    sites: list[tuple[str, str, int, callable]] = []

    for node in ast.walk(tree):
        ln = getattr(node, "lineno", None)
        if ln is None or ln not in lines:
            continue
        if isinstance(node, ast.Compare):
            for k, op in enumerate(node.ops):
                if type(op) in _CMP_SWAP:
                    def mk(n=node, k=k, op=op):
                        n.ops[k] = _CMP_SWAP[type(op)]()
                    sites.append(("cmp", f"{type(op).__name__}->{_CMP_SWAP[type(op)].__name__}", ln, (node, mk)))
        elif isinstance(node, ast.BoolOp):
            def mk(n=node):
                n.op = ast.Or() if isinstance(n.op, ast.And) else ast.And()
            sites.append(("boolop", "and<->or", ln, (node, mk)))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            sites.append(("not", "drop not", ln, (node, "drop_not")))
        elif isinstance(node, ast.BinOp) and type(node.op) in _BIN_SWAP:
            def mk(n=node):
                n.op = _BIN_SWAP[type(n.op)]()
            sites.append(("binop", f"{type(node.op).__name__}->{_BIN_SWAP[type(node.op)].__name__}", ln, (node, mk)))
        elif isinstance(node, ast.Constant) and id(node) not in docs:
            v = node.value
            if isinstance(v, bool):
                def mk(n=node):
                    n.value = not n.value
                sites.append(("const", f"{v}->{not v}", ln, (node, mk)))
            elif isinstance(v, int) and not isinstance(v, bool):
                def mk(n=node):
                    n.value = n.value + 1
                sites.append(("const", f"{v}->{v + 1}", ln, (node, mk)))
            elif isinstance(v, str) and v and len(v) < 200:
                def mk(n=node):
                    n.value = "XX" + n.value + "XX" if not n.value.isspace() else ""
                sites.append(("const", f"str {v[:20]!r} changed", ln, (node, mk)))
        elif isinstance(node, ast.If):
            sites.append(("negate-if", "if cond -> if not cond", ln, (node, "negate_if")))
        elif isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            sites.append(("return", "return value -> None", ln, (node, "return_none")))
        if isinstance(node, (ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Raise)) \
                and not (isinstance(node, ast.Expr) and id(getattr(node, "value", None)) in docs):
            sites.append(("delete", f"delete {type(node).__name__}", ln, (node, "delete")))

    mutants: list[Mutant] = []
    for op, detail, ln, (target, action) in sites:
        new_tree = copy.deepcopy(tree)
        # locate the twin of `target` in the copy by walk order
        orig_nodes = list(ast.walk(tree))
        idx = next(i for i, n in enumerate(orig_nodes) if n is target)
        twin = list(ast.walk(new_tree))[idx]
        try:
            if callable(action):
                # re-bind the closure to the twin node
                _apply_callable(action, target, twin)
            elif action == "drop_not":
                _replace_node(new_tree, twin, twin.operand)
            elif action == "negate_if":
                twin.test = ast.UnaryOp(op=ast.Not(), operand=twin.test)
            elif action == "return_none":
                twin.value = ast.Constant(value=None)
            elif action == "delete":
                _replace_stmt(new_tree, twin, ast.Pass())
            ast.fix_missing_locations(new_tree)
            src = ast.unparse(new_tree)
            compile(src, path, "exec")
        except Exception:
            continue
        mutants.append(Mutant(path, ln, op, detail, src))
    return mutants


def _apply_callable(fn, orig, twin) -> None:
    # The closures above capture `n=node` as a default argument; call with the twin instead.
    fn(twin) if fn.__code__.co_argcount >= 1 else fn()


def _replace_node(tree: ast.AST, old: ast.AST, new: ast.AST) -> None:
    for parent in ast.walk(tree):
        for fname, value in ast.iter_fields(parent):
            if value is old:
                setattr(parent, fname, new)
                return
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if item is old:
                        value[i] = new
                        return


def _replace_stmt(tree: ast.AST, old: ast.stmt, new: ast.stmt) -> None:
    _replace_node(tree, old, new)


def run_mutation(cfg: Config, ws: Path, py: Path, *, solution_patch: str, test_files: dict[str, str],
                 f2p: list[str], max_mutants: int = 40, seed: int = 7, timeout: float = 120) -> dict:
    lines = added_lines(solution_patch)
    prepare(cfg, ws, solution_patch=solution_patch, test_files=test_files)
    all_mutants: list[Mutant] = []
    baseline_ok: dict[str, bool] = {}
    for rel, lns in lines.items():
        if not rel.endswith(".py") or not lns:
            continue
        text = (ws / rel).read_text()
        all_mutants.extend(generate(rel, text, lns))
    rng = random.Random(seed)
    # stratified sample: round-robin over operator kinds so no single kind dominates
    by_op: dict[str, list[Mutant]] = {}
    for m in all_mutants:
        by_op.setdefault(m.op, []).append(m)
    for v in by_op.values():
        rng.shuffle(v)
    sample: list[Mutant] = []
    while len(sample) < max_mutants and any(by_op.values()):
        for k in sorted(by_op):
            if by_op[k] and len(sample) < max_mutants:
                sample.append(by_op[k].pop())
    targets = sorted({n.split("::", 1)[0] for n in f2p})
    # baseline: the unparsed (reformatted) solution must still pass, or mutating that file is meaningless
    for rel in {m.file for m in sample}:
        prepare(cfg, ws, solution_patch=solution_patch, test_files=test_files)
        original = (ws / rel).read_text()
        (ws / rel).write_text(ast.unparse(ast.parse(original)))
        res = run_pytest(cfg, ws, py, targets=targets, timeout=timeout)
        baseline_ok[rel] = all(res.results.get(n) in PASSING for n in f2p)
    sample = [m for m in sample if baseline_ok.get(m.file)]
    for m in sample:
        prepare(cfg, ws, solution_patch=solution_patch, test_files=test_files)
        (ws / m.file).write_text(m.source)
        res = run_pytest(cfg, ws, py, targets=targets, timeout=timeout)
        if res.timed_out:
            m.killed, m.reason = True, "timeout"
        elif res.collect_errors:
            m.killed, m.reason = True, "collection error"
        else:
            failing = [n for n in f2p if res.results.get(n) not in PASSING]
            m.killed = bool(failing)
            m.reason = f"{len(failing)} feature tests failed" if failing else "survived"
    prepare(cfg, ws, solution_patch=solution_patch, test_files=test_files)
    killed = sum(1 for m in sample if m.killed)
    total = len(sample)
    return {
        "generated": len(all_mutants),
        "evaluated": total,
        "killed": killed,
        "score": round(killed / total, 3) if total else None,
        "baseline_ok": baseline_ok,
        "mutants": [m.as_dict() for m in sample],
        "survivors": [m for m in sample if not m.killed],
    }


def survivor_diff(m: Mutant, original_text: str, context: int = 2) -> str:
    """Short human-readable description of a surviving mutant for the strengthening prompt."""
    lines = original_text.splitlines()
    a = max(0, m.line - 1 - context)
    b = min(len(lines), m.line + context)
    snippet = "\n".join(f"{i + 1:5d}  {lines[i]}" for i in range(a, b))
    return f"{m.file}:{m.line}  mutation: {m.detail}\n{snippet}"

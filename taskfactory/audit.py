"""Deterministic task audits: hidden-requirement literals and solution leakage."""

from __future__ import annotations

import ast
import re

from .repomap import RepoMap


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def asserted_literals(tests: str) -> list[str]:
    """String constants that appear inside assert statements or pytest.raises(match=...)."""
    out: list[str] = []
    try:
        tree = ast.parse(tests)
    except SyntaxError:
        return out
    for node in ast.walk(tree):
        scope = None
        if isinstance(node, ast.Assert):
            scope = node.test
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("raises", "warns"):
            for kw in node.keywords:
                if kw.arg == "match":
                    scope = kw.value
        if scope is None:
            continue
        for sub in ast.walk(scope):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                out.append(sub.value)
    return out


def _own_literals(tests: str) -> str:
    """Text the tests themselves define (inputs, messages they raise) and may therefore assert on."""
    try:
        tree = ast.parse(tests)
    except SyntaxError:
        return ""
    checked = {id(sub) for node in ast.walk(tree) if isinstance(node, ast.Assert) for sub in ast.walk(node)}
    checked |= {id(kw.value) for node in ast.walk(tree) if isinstance(node, ast.Call) for kw in node.keywords
                if kw.arg == "match"}
    return "\n".join(_norm(n.value).lower() for n in ast.walk(tree)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in checked)


def _template_patterns(instruction: str) -> list[re.Pattern]:
    """Quoted messages with {placeholders} or <placeholders>, as patterns matching their filled-in form."""
    out = []
    for groups in re.findall(r"`([^`\n]+)`|\"([^\"\n]+)\"", instruction):
        text = _norm("".join(groups)).lower()
        parts = re.split(r"\{[^{}]*\}|<[^<>]*>", text)
        if len(parts) > 1 and sum(len(p.strip()) for p in parts) >= 8:
            out.append(re.compile(".+?".join(re.escape(p) for p in parts)))
    return out


def deterministic_audit(instruction: str, tests: str, solution_patch: str, base_map: RepoMap) -> dict:
    issues: list[str] = []
    instr_n = _norm(instruction).lower()
    base_text = _norm("\n".join(base_map.files.values())).lower()
    own = _own_literals(tests)
    templates = _template_patterns(instruction)
    checked = 0
    unexplained: list[str] = []
    for lit in asserted_literals(tests):
        s = _norm(lit)
        # regex patterns: compare on the literal words only
        words = re.sub(r"\\[A-Za-z]|[\^\$\.\*\+\?\(\)\[\]\{\}\|\\]", " ", s)
        words = _norm(words)
        if len(words) < 6 or not re.search(r"[A-Za-z]{3}", words):
            continue
        checked += 1
        if s.lower() in instr_n or words.lower() in instr_n or s.lower() in base_text:
            continue
        if s.lower() in own or any(t.search(s.lower()) for t in templates):
            continue
        # accept when every word of length >= 4 is present in the statement
        toks = [t for t in re.findall(r"[A-Za-z][A-Za-z0-9_\-]{3,}", words)]
        if toks and all(t.lower() in instr_n for t in toks):
            continue
        unexplained.append(lit)
    for lit in unexplained[:10]:
        issues.append(f"test asserts the text {lit!r}, which the task statement never states")

    # leakage: three or more consecutive non-trivial solution lines copied into the statement
    added = [l[1:].strip() for l in solution_patch.splitlines() if l.startswith("+") and not l.startswith("+++")]
    instr_lines = {l.strip() for l in instruction.splitlines() if l.strip()}
    run = best = 0
    for line in added:
        trivial = len(line) < 16 or line.startswith(("def ", "class ", "@", "#", '"""', "return", "import", "from "))
        if not trivial and line in instr_lines:
            run += 1
            best = max(best, run)
        elif not trivial:
            run = 0
    if best >= 3:
        issues.append(f"task statement reproduces {best} consecutive lines of the reference implementation")
    return {"issues": issues, "checked_literals": checked, "unexplained_literals": unexplained,
            "max_copied_solution_lines": best}

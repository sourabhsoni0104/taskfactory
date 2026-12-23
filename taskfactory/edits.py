"""Parse and apply SEARCH/REPLACE edit blocks produced by a model.

Format (one or more blocks):

    FILE: src/click/types.py
    <<<<<<< SEARCH
    exact existing lines
    =======
    replacement lines
    >>>>>>> REPLACE

An empty SEARCH section appends REPLACE to the end of the file (or creates it).
Whole-file content may instead be given as:

    FILE: tests/test_x.py
    <<<<<<< WHOLE
    ...
    >>>>>>> WHOLE

A function, method or class can be replaced or added by name, with nothing to quote:

    FILE: src/click/types.py
    <<<<<<< DEFINITION IntRange.convert
    def convert(self, value, param, ctx):
        ...
    >>>>>>> DEFINITION
"""

from __future__ import annotations

import ast
import difflib
import re
import textwrap
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Edit:
    path: str
    search: str
    replace: str
    whole: bool = False
    symbol: str = ""  # qualified name of the definition that `replace` holds


class EditError(ValueError):
    pass


_FILE_RE = re.compile(
    r"^[\s#*>-]*(?:FILE|File|PATH|Path)\s*:?\s*\**\s*`?([\w./-]+\.(?:py|md|toml|txt|cfg|json))`?\**(?:\s.*)?$")
_DEF_RE = re.compile(r"^<{5,}\s*DEFINITION:?\s+`?([A-Za-z_][\w.]*)`?")
_DIFF_HDR = re.compile(r"^\+\+\+ (?:b/)?(\S+)")
_V4A_HDR = re.compile(r"^\*\*\* (?:Update|Add) File:\s*(\S+)")


def _closes_replace(lines: list[str], i: int) -> int | None:
    """Index of the last line of the terminator starting at line i, or None if line i is ordinary content.

    Besides `>>>>>>> REPLACE`, some models close a block with a second `=======`, optionally followed by a bare
    `REPLACE`. That is accepted only where a block can end: before a new block, before a FILE line, or at the end.
    """
    if lines[i].strip().startswith(">>>>>") and "REPLACE" in lines[i]:
        return i
    if lines[i].rstrip() != "=======":
        return None
    j = i + 1
    while j < len(lines) and not lines[j].strip():
        j += 1
    if j < len(lines) and lines[j].strip() == "REPLACE":
        return j
    if j >= len(lines) or _FILE_RE.match(lines[j]) or lines[j].startswith("<<<<<<<") or lines[j].startswith("```"):
        return i
    return None


def parse_edits(text: str) -> list[Edit]:
    lines = text.splitlines()
    edits: list[Edit] = []
    cur_file: str | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        m = _FILE_RE.match(line)
        if m:
            cur_file = m.group(1).strip()
            i += 1
            continue
        stripped = line.strip()
        if stripped.startswith("<<<<<") and "SEARCH" in stripped:
            if cur_file is None:
                # tolerate the filename on the line just above the fence
                prev = lines[i - 1].strip().strip("`*#: ") if i else ""
                if "/" in prev or prev.endswith(".py"):
                    cur_file = prev
                else:
                    raise EditError("SEARCH block without a preceding FILE: line")
            search, replace = [], []
            i += 1
            while i < len(lines) and not re.match(r"^={5,}\s*$", lines[i].strip()):
                search.append(lines[i])
                i += 1
            if i >= len(lines):
                raise EditError(f"unterminated SEARCH block for {cur_file}")
            i += 1
            while i < len(lines) and (end := _closes_replace(lines, i)) is None:
                replace.append(lines[i])
                i += 1
            if i >= len(lines):
                raise EditError(f"unterminated REPLACE block for {cur_file}")
            edits.append(Edit(cur_file, "\n".join(search), "\n".join(replace)))
            i = end + 1
            continue
        m = _DEF_RE.match(stripped)
        if m:
            if cur_file is None:
                raise EditError("DEFINITION block without a preceding FILE: line")
            body = []
            i += 1
            while i < len(lines) and not re.match(r"^(?:>{5,}|={7}\s*$)", lines[i]):
                body.append(lines[i])
                i += 1
            if i >= len(lines):
                raise EditError(f"unterminated DEFINITION block for {m.group(1)} in {cur_file}")
            edits.append(Edit(cur_file, "", "\n".join(body), symbol=m.group(1)))
            i += 1
            continue
        if stripped.startswith("<<<<<<<") and "WHOLE" in stripped:
            if cur_file is None:
                raise EditError("WHOLE block without a preceding FILE: line")
            body = []
            i += 1
            while i < len(lines) and not (lines[i].strip().startswith(">>>>>>>") and "WHOLE" in lines[i]):
                body.append(lines[i])
                i += 1
            if i >= len(lines):
                raise EditError(f"unterminated WHOLE block for {cur_file}")
            edits.append(Edit(cur_file, "", "\n".join(body) + "\n", whole=True))
            i += 1
            continue
        i += 1
    if not edits:
        edits = parse_diff_edits(text)
    return edits


def parse_diff_edits(text: str) -> list[Edit]:
    """Fallback: unified-diff style answers (```diff fences, @@ hunks, possibly without line numbers).

    Each hunk becomes a SEARCH (context + removed lines) / REPLACE (context + added lines) edit.
    """
    edits: list[Edit] = []
    cur_file: str | None = None
    hunk: list[str] | None = None
    in_diff = False

    def flush():
        nonlocal hunk
        if hunk and cur_file:
            search = [l[1:] if l[:1] in (" ", "-") else "" for l in hunk if l[:1] in (" ", "-", "")]
            replace = [l[1:] if l[:1] in (" ", "+") else "" for l in hunk if l[:1] in (" ", "+", "")]
            while search and not search[-1].strip() and replace and not replace[-1].strip():
                search.pop()
                replace.pop()
            if search != replace:
                edits.append(Edit(cur_file, "\n".join(search), "\n".join(replace)))
        hunk = None

    v4a = False
    for line in text.splitlines():
        if line.startswith("*** Begin Patch"):
            flush()
            v4a = in_diff = True
            continue
        if line.startswith("*** End Patch"):
            flush()
            v4a = in_diff = False
            continue
        m = _V4A_HDR.match(line) or _FILE_RE.match(line) or _DIFF_HDR.match(line)
        if m and not (in_diff and line.startswith(("+ ", "- "))):
            flush()
            cur_file = m.group(1).strip()
            continue
        if line.startswith("*** "):
            continue
        if line.strip().startswith("```"):
            flush()
            if not v4a:
                in_diff = not in_diff
            continue
        if not in_diff or line.startswith(("--- ", "diff --git", "index ")):
            continue
        if line.startswith("@@"):
            flush()
            hunk = []
            continue
        if hunk is None:
            hunk = []
        if "\\n" in line and re.search(r"\\n[+\- ]", line):
            # some models leak JSON escapes into diff lines: "+a\\n+b" -> two lines
            hunk.extend(part.replace('\\"', '"') for part in line.split("\\n"))
        else:
            hunk.append(line)
    flush()
    return edits


def _find(haystack: str, needle: str) -> tuple[int, int] | None:
    """Exact match first; then a match that ignores trailing whitespace and
    uniform indentation drift, which weaker models introduce."""
    idx = haystack.find(needle)
    if idx != -1:
        if haystack.find(needle, idx + 1) != -1:
            raise EditError("SEARCH text matches more than once; include more context")
        return idx, idx + len(needle)
    h_lines = haystack.split("\n")
    n_lines = [l.rstrip() for l in needle.split("\n")]
    while n_lines and not n_lines[0].strip():
        n_lines.pop(0)
    while n_lines and not n_lines[-1].strip():
        n_lines.pop()
    if not n_lines:
        return None
    stripped_needle = [l.strip() for l in n_lines]
    hits = []
    for start in range(len(h_lines) - len(n_lines) + 1):
        if all(h_lines[start + k].strip() == stripped_needle[k] for k in range(len(n_lines))):
            hits.append(start)
    if len(hits) > 1:
        raise EditError("SEARCH text matches more than once; include more context")
    if not hits:
        return None
    start = hits[0]
    a = sum(len(l) + 1 for l in h_lines[:start])
    b = a + sum(len(l) + 1 for l in h_lines[start : start + len(n_lines)]) - 1
    return a, b


def _closest(haystack: str, needle: str, context: int = 2, limit: int = 30) -> str:
    """The real lines most like a failed SEARCH, so that a retry can copy them instead of guessing again."""
    h_lines = haystack.splitlines()
    index: dict[str, list[int]] = {}
    for i, line in enumerate(h_lines):
        index.setdefault(line.strip(), []).append(i)
    wanted = [ln.strip() for ln in needle.splitlines() if ln.strip()]
    votes: dict[int, float] = {}
    for k, line in enumerate(wanted):
        close = [line] if line in index else difflib.get_close_matches(line, index, n=2, cutoff=0.5)
        if not close:  # one long line, of which the model wrote only the beginning
            close = [h for h in index if len(line) >= 6 and h.startswith(line)][:2]
        for match in close:
            for i in index[match][:20]:
                votes[i - k] = votes.get(i - k, 0) + min(len(line), 40)
    if not votes:
        return ""
    start = max(0, max(votes, key=lambda i: (votes[i], -i)))
    a, b = max(0, start - context), min(len(h_lines), start + min(len(wanted), limit) + context)
    return f"\nThe closest actual lines in the file ({a + 1}-{b}) are:\n" + "\n".join(h_lines[a:b])[:1500] + "\n"


def _reindent(replace: str, original: str, search: str) -> str:
    """If the model dropped/added a uniform indent, shift REPLACE to match the file."""
    def lead(s: str) -> int | None:
        for l in s.split("\n"):
            if l.strip():
                return len(l) - len(l.lstrip(" "))
        return None
    lo, ls = lead(original), lead(search)
    if lo is None or ls is None or lo == ls:
        return replace
    delta = lo - ls
    out = []
    for l in replace.split("\n"):
        if not l.strip():
            out.append(l)
        elif delta > 0:
            out.append(" " * delta + l)
        else:
            cut = min(-delta, len(l) - len(l.lstrip(" ")))
            out.append(l[cut:])
    return "\n".join(out)


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _span(node: ast.AST) -> tuple[int, int]:
    """0-based start (decorators included) and end line of a definition."""
    return min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1, node.end_lineno


def _dedent(code: str) -> str:
    """Remove the first line's indentation from every line, tolerating lines (say, in a docstring) that have less."""
    code = code.strip("\n")
    depth = len(code) - len(code.lstrip(" "))
    return "\n".join(ln[min(depth, len(ln) - len(ln.lstrip(" "))):] for ln in code.split("\n")).rstrip()


def _put_definition(path: str, current: str, symbol: str, code: str) -> str:
    """Replace the definition called `symbol`, or add it: to the end of its class, or to the end of the module."""
    code = _dedent(code)
    *parents, name = symbol.split(".")
    try:
        new = ast.parse(code).body
        tree = ast.parse(current)
    except SyntaxError as exc:
        raise EditError(f"DEFINITION {symbol} for {path} does not parse: {exc}") from exc
    if not new or any(not isinstance(n, _DEFS) or n.name != name for n in new):
        raise EditError(f"DEFINITION {symbol} must contain the complete definition of `{name}` and nothing else")
    scope: ast.AST = tree
    for parent in parents:
        scope = next((n for n in scope.body if isinstance(n, ast.ClassDef) and n.name == parent), None)
        if scope is None:
            raise EditError(f"no class {parent} in {path}")
    lines = current.splitlines()
    old = [n for n in scope.body if isinstance(n, _DEFS) and n.name == name]
    indent = " " * (scope.body[0].col_offset if parents else 0)
    block = textwrap.indent(code, indent).splitlines()
    if old:  # several when a property has setters or a function has overloads: they are contiguous in practice
        a, b = _span(old[0])[0], _span(old[-1])[1]
        between = [n for n in scope.body if a < n.lineno <= b and n not in old]
        if between or (len(old) > 1 and len(new) == 1):
            raise EditError(f"{symbol} has {len(old)} definitions in {path}; use SEARCH/REPLACE to change one of them")
        return "\n".join(lines[:a] + block + lines[b:]) + "\n"
    if parents:
        end = scope.end_lineno
        return "\n".join([*lines[:end], "", *block, *lines[end:]]) + "\n"
    return current.rstrip("\n") + "\n\n\n" + "\n".join(block) + "\n"


def apply_edits(root: Path, edits: list[Edit], allowed: callable | None = None,
                virtual: dict[str, str] | None = None) -> list[str]:
    """Apply edits under root (or to the in-memory `virtual` files). Returns touched paths."""
    touched: list[str] = []
    pending: dict[str, str] = {}

    def read(path: str) -> str | None:
        if path in pending:
            return pending[path]
        if virtual is not None and path in virtual:
            return virtual[path]
        p = root / path
        return p.read_text() if p.is_file() else None

    for e in edits:
        if not e.whole and not e.symbol and e.search.strip() and e.search == e.replace:
            continue  # models pad answers with edits that change nothing; a mismatch there must not sink the rest
        path = e.path.strip()
        while path.startswith("./"):
            path = path[2:]
        if path.startswith("/") or ".." in Path(path).parts:
            raise EditError(f"path escapes repository: {path}")
        if allowed and not allowed(path):
            raise EditError(f"editing {path} is not allowed in this step")
        current = read(path)
        if e.whole:
            new = e.replace
        elif e.symbol:
            if current is None:
                raise EditError(f"{path} does not exist")
            new = _put_definition(path, current, e.symbol, e.replace)
        elif not e.search.strip():
            base = current or ""
            sep = "" if not base or base.endswith("\n") else "\n"
            new = base + sep + e.replace.rstrip("\n") + "\n"
        else:
            if current is None:
                raise EditError(f"{path} does not exist; use an empty SEARCH to create it")
            span = _find(current, e.search)
            if span is None:
                snippet = e.search.strip().splitlines()[0][:100] if e.search.strip() else ""
                raise EditError(f"SEARCH text not found in {path} (first line: {snippet!r}){_closest(current, e.search)}")
            a, b = span
            original = current[a:b]
            repl = e.replace if original == e.search else _reindent(e.replace, original, e.search)
            new = current[:a] + repl + current[b:]
        pending[path] = new
        if path not in touched:
            touched.append(path)
    for path, content in pending.items():
        if virtual is not None and path in virtual:
            virtual[path] = content
        else:
            p = root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
    return touched


_CODE_FENCE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S)


def extract_code(text: str) -> str:
    """Largest fenced code block, or the raw text if none."""
    blocks = _CODE_FENCE.findall(text)
    if blocks:
        return max(blocks, key=len).rstrip() + "\n"
    return text.strip() + "\n"

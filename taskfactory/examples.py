"""Execute the examples in instruction.md against the reference solution.

Models write plausible but sometimes wrong example output (for instance, click
prefixes parameter errors with "Invalid value for '--opt':"). For every example of
the form

    ```python                 ```console
    <code defining a click    $ python script.py --flag 1
     command or group>        <claimed output>
    ```                       ```

the command is run with click.testing.CliRunner against the reference
implementation and the claimed output is replaced by the real one. Examples that
cannot be executed are left untouched and reported.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

from .config import child_env

HARNESS = r'''
import importlib.util, json, sys
import click
from click.testing import CliRunner

spec = importlib.util.spec_from_file_location("tf_example", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
cmds = [v for v in vars(mod).values() if isinstance(v, click.Command)]
subs = set()
for c in cmds:
    if isinstance(c, click.Group):
        subs.update(id(x) for x in c.commands.values())
roots = [c for c in cmds if id(c) not in subs] or cmds
if not roots:
    print(json.dumps({"error": "no click command found"}))
    sys.exit(0)
cmd = roots[-1]
out = []
for prog, args, env in json.loads(sys.argv[2]):
    r = CliRunner().invoke(cmd, args, prog_name=prog, env=env or None)
    exc = r.exception if r.exception is not None and not isinstance(r.exception, SystemExit) else None
    out.append({"output": r.output, "exit_code": r.exit_code, "exception": repr(exc) if exc else None})
print(json.dumps({"results": out}))
'''

DOCTEST_HARNESS = r'''
import contextlib, io, json, sys
src = json.loads(sys.argv[1])
ns = {"__name__": "__tf_doctest__"}
out = []
for stmt in src:
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = compile(stmt, "<example>", "single")
            exec(code, ns)
        out.append({"output": buf.getvalue()})
    except BaseException as exc:  # noqa: BLE001 - examples may show raised errors
        name = type(exc).__name__
        msg = getattr(exc, "format_message", None)
        text = msg() if callable(msg) else str(exc)
        out.append({"output": buf.getvalue() + (f"{name}: {text}" if text else name) + "\n", "raised": name})
print(json.dumps(out))
'''

_BLOCK = re.compile(r"```([A-Za-z0-9_+-]*)[ \t]*\n(.*?)```", re.S)
_SHELL_LANGS = {"", "console", "bash", "shell", "sh", "text", "shell-session", "zsh"}


def _parse_session(body: str) -> list[tuple[str, list[str]]] | None:
    """Split a console block into (command, output lines) pairs."""
    pairs: list[tuple[str, list[str]]] = []
    for line in body.splitlines():
        if line.startswith("$ "):
            pairs.append((line[2:].strip(), []))
        elif pairs:
            pairs[-1][1].append(line)
        elif line.strip():
            return None
    return pairs or None


def _split_command(cmd: str) -> tuple[str, list[str], dict[str, str]] | None:
    if any(tok in cmd for tok in ("|", ">", "<", "&&", ";", "`", "$(")):
        return None
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return None
    env: dict[str, str] = {}
    while toks and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", toks[0]):
        k, v = toks.pop(0).split("=", 1)
        env[k] = v
    if not toks:
        return None
    if toks[0] in ("python", "python3") and len(toks) >= 2:
        if toks[1] == "-m":
            return None
        return Path(toks[1]).name, toks[2:], env
    return toks[0], toks[1:], env


def _parse_doctest(body: str) -> list[tuple[str, list[str]]] | None:
    """Split a >>> block into (statement source, claimed output lines)."""
    items: list[tuple[list[str], list[str]]] = []
    for line in body.splitlines():
        if line.startswith(">>> "):
            items.append(([line[4:]], []))
        elif line.startswith("... ") or line == "...":
            if not items:
                return None
            items[-1][0].append(line[4:])
        elif items:
            items[-1][1].append(line)
    if not items:
        return None
    return [("\n".join(src) + "\n", out) for src, out in items]


def _verify_doctest(body: str, src_dir: Path, python: Path, timeout: float, report: dict) -> str | None:
    items = _parse_doctest(body)
    if not items:
        return None
    report["examples"] += 1
    env = child_env(PYTHONPATH=str(src_dir), COLUMNS="80", PYTHONDONTWRITEBYTECODE="1")
    with tempfile.TemporaryDirectory(prefix="tf-dt-") as d:
        h = Path(d) / "harness.py"
        h.write_text(DOCTEST_HARNESS)
        try:
            proc = subprocess.run([str(python), str(h), json.dumps([src for src, _ in items])], cwd=d, env=env,
                                  capture_output=True, text=True, timeout=timeout)
            results = json.loads(proc.stdout.strip().splitlines()[-1])
        except (subprocess.TimeoutExpired, json.JSONDecodeError, IndexError) as exc:
            report["skipped"].append({"block": body[:120], "reason": f"doctest harness failed: {exc}"})
            return None
    lines: list[str] = []
    for (src, claimed), r in zip(items, results, strict=True):
        src_lines = src.rstrip("\n").split("\n")
        lines.append(">>> " + src_lines[0])
        lines.extend("... " + l for l in src_lines[1:])
        actual = r["output"].rstrip("\n").splitlines()
        claimed_trim = list(claimed)
        while claimed_trim and not claimed_trim[-1].strip():
            claimed_trim.pop()
        report["executed"] += 1
        if [l.rstrip() for l in actual] != [l.rstrip() for l in claimed_trim]:
            report["corrected"] += 1
            report["changes"].append({"cmd": src_lines[0], "claimed": "\n".join(claimed_trim), "actual": "\n".join(actual)})
        lines.extend(actual)
    return "\n".join(lines) + "\n"


def verify_examples(instruction: str, src_dir: Path, python: Path, timeout: float = 60) -> tuple[str, dict]:
    report: dict = {"examples": 0, "executed": 0, "corrected": 0, "skipped": [], "changes": []}
    blocks = list(_BLOCK.finditer(instruction))
    new_text = instruction
    offset = 0
    last_code: str | None = None
    for m in blocks:
        lang, body = m.group(1).lower(), m.group(2)
        if lang in ("python", "py", "pycon", "") and body.lstrip().startswith(">>> "):
            new_body = _verify_doctest(body, src_dir, python, timeout, report)
            if new_body is not None:
                start, end = m.start(2) + offset, m.end(2) + offset
                new_text = new_text[:start] + new_body + new_text[end:]
                offset += len(new_body) - (m.end(2) - m.start(2))
            continue
        if lang in ("python", "py"):
            last_code = body if re.search(r"@click\.(command|group)|click\.(Command|Group)\(", body) else last_code
            continue
        if lang not in _SHELL_LANGS or "$ " not in body:
            continue
        session = _parse_session(body)
        if not session or last_code is None:
            continue
        report["examples"] += 1
        runs, keep = [], []
        for cmd, _ in session:
            sp = _split_command(cmd)
            keep.append(sp is not None)
            if sp:
                runs.append(sp)
        if not runs:
            report["skipped"].append({"block": body[:120], "reason": "no runnable commands"})
            continue
        with tempfile.TemporaryDirectory(prefix="tf-ex-") as d:
            script = Path(d) / "example.py"
            script.write_text(last_code)
            harness = Path(d) / "harness.py"
            harness.write_text(HARNESS)
            env = child_env(PYTHONPATH=str(src_dir), COLUMNS="80", PYTHONDONTWRITEBYTECODE="1")
            try:
                proc = subprocess.run([str(python), str(harness), str(script), json.dumps(runs)], cwd=d, env=env,
                                      capture_output=True, text=True, timeout=timeout)
                data = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
            except (subprocess.TimeoutExpired, json.JSONDecodeError, IndexError) as exc:
                report["skipped"].append({"block": body[:120], "reason": f"harness failed: {exc}"})
                continue
        if "results" not in data:
            report["skipped"].append({"block": body[:120], "reason": data.get("error") or proc.stderr[-300:]})
            continue
        results = iter(data["results"])
        lines: list[str] = []
        for (cmd, claimed), runnable in zip(session, keep, strict=True):
            lines.append(f"$ {cmd}")
            if not runnable:
                lines.extend(claimed)
                continue
            r = next(results)
            if r.get("exception"):
                report["skipped"].append({"cmd": cmd, "reason": r["exception"]})
                lines.extend(claimed)
                continue
            report["executed"] += 1
            actual = r["output"].rstrip("\n").splitlines()
            claimed_trim = [l for l in claimed]
            while claimed_trim and not claimed_trim[-1].strip():
                claimed_trim.pop()
            if [l.rstrip() for l in actual] != [l.rstrip() for l in claimed_trim]:
                report["corrected"] += 1
                report["changes"].append({"cmd": cmd, "claimed": "\n".join(claimed_trim), "actual": "\n".join(actual)})
            lines.extend(actual)
        new_body = "\n".join(lines) + "\n"
        start, end = m.start(2) + offset, m.end(2) + offset
        new_text = new_text[:start] + new_body + new_text[end:]
        offset += len(new_body) - (m.end(2) - m.start(2))
    return new_text, report

"""Run the target repository's pytest suite in a workspace and collect per-test outcomes."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config, child_env
from .repo import apply_patch, reset_workspace, write_files

TEMPLATES = Path(__file__).resolve().parent / "templates"
PASSING = {"passed", "xfailed"}


@dataclass
class RunResult:
    results: dict[str, str]
    collect_errors: list[str]
    exit_code: int
    output: str
    seconds: float
    timed_out: bool = False
    extra: dict = field(default_factory=dict)

    def passed(self, nodeid: str) -> bool:
        return self.results.get(nodeid) in PASSING

    def failing(self, nodeids: list[str]) -> list[str]:
        return [n for n in nodeids if not self.passed(n)]


def prepare(cfg: Config, ws: Path, *, solution_patch: str | None, test_files: dict[str, str] | None,
            overrides: dict[str, str] | None = None) -> None:
    reset_workspace(ws, cfg.base_commit)
    if solution_patch:
        apply_patch(ws, solution_patch)
    if test_files:
        write_files(ws, test_files)
    if overrides:
        write_files(ws, overrides)


def run_pytest(cfg: Config, ws: Path, py: Path, targets: list[str] | None = None, timeout: float = 900,
               extra_args: list[str] | None = None) -> RunResult:
    fd, out_path = tempfile.mkstemp(prefix="tf-outcomes-", suffix=".json")
    os.close(fd)
    env = child_env()
    env.pop("PYTHONHOME", None)
    env["TF_OUTCOMES"] = out_path
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = os.pathsep.join([str(TEMPLATES), str(ws / cfg.repo["import_root"])])
    env["COLUMNS"] = "80"
    env.pop("FORCE_COLOR", None)
    env.pop("NO_COLOR", None)
    cmd = [str(py), "-m", "pytest", "-p", "tf_outcomes", "-p", "no:cacheprovider", "--continue-on-collection-errors", "-q", "-rfE", "--tb=short",
           *(extra_args or []), *(targets or [cfg.repo["tests_dir"]])]
    t0 = time.time()
    timed_out = False
    try:
        proc = subprocess.run(cmd, cwd=ws, env=env, capture_output=True, text=True, timeout=timeout)
        output, code = proc.stdout + proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        code, timed_out = -9, True
    secs = time.time() - t0
    results: dict[str, str] = {}
    collect_errors: list[str] = []
    try:
        data = json.loads(Path(out_path).read_text() or "{}")
        results = data.get("results", {})
        collect_errors = data.get("__collect_errors__", [])
    except (json.JSONDecodeError, FileNotFoundError):
        pass
    finally:
        Path(out_path).unlink(missing_ok=True)
    return RunResult(results, collect_errors, code, output, secs, timed_out)


def run_state(cfg: Config, ws: Path, py: Path, *, solution_patch: str | None, test_files: dict[str, str] | None,
              targets: list[str] | None = None, timeout: float = 900) -> RunResult:
    prepare(cfg, ws, solution_patch=solution_patch, test_files=test_files)
    return run_pytest(cfg, ws, py, targets=targets, timeout=timeout)


_VOLATILE = [
    (re.compile(r" in \d+(?:\.\d+)?s( \(\d+:\d+:\d+\))?"), " in <t>s"),
    (re.compile(r"0x[0-9a-fA-F]{6,}"), "0x…"),
    (re.compile(r"/(?:private/)?(?:var/folders|tmp)/[^\s'\"]+"), "<tmp>"),
    (re.compile(r"/[^\s'\"]+/builds/[^\s/'\"]+/repo/"), ""),
]


def normalize_output(text: str) -> str:
    """Drop run-to-run noise (timings, addresses, temp paths) so prompts are stable and cacheable."""
    for rx, rep in _VOLATILE:
        text = rx.sub(rep, text)
    return text


def failure_report(res: RunResult, nodeids: list[str], limit: int = 6000) -> str:
    """Extract pytest's short failure sections for the given failing tests."""
    out = res.output
    marker = "= FAILURES ="
    idx = out.find(marker)
    body = out[idx:] if idx != -1 else out
    if res.collect_errors:
        eidx = out.find("= ERRORS =")
        if eidx != -1:
            body = out[eidx:]
    lines = [f"failing: {', '.join(nodeids[:20])}"]
    if res.collect_errors:
        lines.append(f"collection errors: {res.collect_errors}")
    lines.append(normalize_output(body)[-limit:])
    return "\n".join(lines)

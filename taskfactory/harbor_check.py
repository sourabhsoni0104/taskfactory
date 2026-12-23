"""Stage 8: the official validation matrix with Harbor (nop must score 0.0, oracle 1.0)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .config import rel
from .log import log

EXPECTED = {"nop": 0.0, "oracle": 1.0}


def harbor_bin() -> str | None:
    env = os.environ.get("HARBOR_BIN")
    if env:
        return env
    local = Path(__file__).resolve().parent.parent / ".venv" / "bin" / "harbor"
    if local.is_file():
        return str(local)
    return shutil.which("harbor")


def _rewards(job_dir: Path) -> list[dict]:
    found = []
    for p in sorted(job_dir.rglob("result.json")):
        try:
            data = json.loads(p.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if "verifier_result" not in data and "trial_name" not in data:
            continue
        vr = data.get("verifier_result") or {}
        rewards = vr.get("rewards") if isinstance(vr, dict) else None
        exc = data.get("exception_info")
        found.append({"trial_dir": rel(p.parent), "rewards": rewards,
                      "exception": (exc or {}).get("exception_type") if isinstance(exc, dict) else exc})
    return found


def lint(task_dir: Path) -> dict:
    """`harbor lint` with its default rules; findings as JSON."""
    hb = harbor_bin()
    if not hb:
        return {"status": "skipped"}
    proc = subprocess.run([hb, "lint", str(task_dir), "--json"], capture_output=True, text=True, timeout=300)
    try:
        findings = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        findings = [{"raw": (proc.stdout + proc.stderr)[-500:]}]
    return {"status": "pass" if proc.returncode == 0 and not findings else "fail", "findings": findings}


def run_matrix(task_dir: Path, out_root: Path, agents=("nop", "oracle"), timeout: float = 3600) -> dict:
    hb = harbor_bin()
    if not hb:
        return {"status": "skipped", "reason": "harbor CLI not found on PATH (set HARBOR_BIN)"}
    lint_result = lint(task_dir)
    log.info("harbor lint %s: %s", task_dir.name, lint_result["status"])
    results = {}
    for agent in agents:
        out = out_root / task_dir.name / agent
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        cmd = [hb, "run", "-p", str(task_dir), "-a", agent, "-k", "1", "-o", str(out), "--no-delete", "-y"]
        log.info("harbor: %s", " ".join(cmd))
        t0 = time.time()
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            output, code = proc.stdout + proc.stderr, proc.returncode
        except subprocess.TimeoutExpired:
            output, code = "timeout", -9
        (out / "harbor-cli.log").write_text(" ".join(cmd) + "\n\n" + output)
        trials = _rewards(out)
        reward = None
        if trials and trials[0]["rewards"]:
            r = trials[0]["rewards"]
            reward = r.get("reward", next(iter(r.values()))) if isinstance(r, dict) else r
        ok = reward is not None and abs(float(reward) - EXPECTED[agent]) < 1e-9
        results[agent] = {"command": " ".join(["harbor", *(rel(c) for c in cmd[1:])]), "exit_code": code, "reward": reward, "expected": EXPECTED[agent],
                          "pass": ok, "seconds": round(time.time() - t0, 1), "trials": trials,
                          "log": rel(out / "harbor-cli.log")}
        log.info("harbor %s: reward=%s expected=%s %s", agent, reward, EXPECTED[agent], "OK" if ok else "MISMATCH")
    status = "pass" if all(r["pass"] for r in results.values()) and lint_result["status"] != "fail" else "fail"
    return {"status": status, "lint": lint_result, "agents": results}

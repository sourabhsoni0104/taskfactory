#!/usr/bin/env python3
"""Harbor verifier for a task-factory package.

1. Restore every pre-existing test file to the base commit (the solver may not
   weaken the regression suite), then install the hidden feature tests.
2. Run the repository's own pytest suite once, recording per-test outcomes.
3. Reward:
     any pass_to_pass test not passing   -> 0.0
     otherwise                           -> passed fail_to_pass / total fail_to_pass
4. Write /logs/verifier/reward.txt plus a JSON breakdown for inspection.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
LOGS = Path(os.environ.get("TF_LOG_DIR", "/logs/verifier"))
REPO = Path(os.environ.get("TF_REPO_DIR", os.getcwd()))
PASSING = {"passed", "xfailed"}


def load(name):
    return json.loads((TESTS / name).read_text())


def main():
    LOGS.mkdir(parents=True, exist_ok=True)
    meta = load("task_meta.json")
    f2p = load("fail_to_pass.json")
    p2p = load("pass_to_pass.json")

    # 1. pristine regression tests + hidden feature tests
    restore = meta.get("restore_paths", [meta["tests_dir"]])
    subprocess.run(["git", "checkout", "-q", meta["base_commit"], "--", *restore], cwd=REPO, check=False)
    subprocess.run(["git", "clean", "-fdq", "--", meta["tests_dir"]], cwd=REPO, check=False)
    # Files the solver may have added that would run code or change pytest's behaviour during grading.
    hooks = {"conftest.py", "sitecustomize.py", "usercustomize.py", "pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg"}
    listed = subprocess.run(["git", "ls-files", "--others", "-z"], cwd=REPO, capture_output=True, text=True)
    for rel in filter(None, listed.stdout.split("\0")):
        if Path(rel).name in hooks or rel.endswith(".pth"):
            (REPO / rel).unlink(missing_ok=True)
    files_root = TESTS / "files"
    for src in sorted(files_root.rglob("*")):
        if src.is_file():
            dst = REPO / src.relative_to(files_root)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)

    # 2. one pytest run over the whole suite
    out_json = LOGS / "outcomes.json"
    env = dict(os.environ, TF_OUTCOMES=str(out_json), PYTHONDONTWRITEBYTECODE="1")
    env["PYTHONPATH"] = os.pathsep.join([str(TESTS)] + [p for p in [env.get("PYTHONPATH")] if p])
    config = ["-c", "pyproject.toml"] if (REPO / "pyproject.toml").is_file() else []
    cmd = [sys.executable, "-m", "pytest", *config, "-p", "tf_outcomes", "-p", "no:cacheprovider",
           "--continue-on-collection-errors", "-q", "-rfE", "--tb=short", meta["tests_dir"]]
    with open(LOGS / "pytest.log", "w") as fh:
        proc = subprocess.run(cmd, cwd=REPO, env=env, stdout=fh, stderr=subprocess.STDOUT)

    results = {}
    collect_errors = []
    if out_json.is_file():
        data = json.loads(out_json.read_text())
        results = data.get("results", {})
        collect_errors = data.get("__collect_errors__", [])

    # 3. reward
    f2p_pass = [t for t in f2p if results.get(t) in PASSING]
    f2p_fail = [t for t in f2p if results.get(t) not in PASSING]
    p2p_fail = [t for t in p2p if results.get(t) not in PASSING]
    if p2p_fail:
        reward = 0.0
    elif not f2p:
        reward = 0.0
    else:
        reward = len(f2p_pass) / len(f2p)

    summary = {
        "reward": reward,
        "pytest_exit_code": proc.returncode,
        "fail_to_pass": {"total": len(f2p), "passed": len(f2p_pass), "failing": f2p_fail},
        "pass_to_pass": {"total": len(p2p), "failing_count": len(p2p_fail), "failing": p2p_fail[:200]},
        "collect_errors": collect_errors,
    }
    (LOGS / "summary.json").write_text(json.dumps(summary, indent=2))
    (LOGS / "reward.txt").write_text(f"{reward:.6g}\n")
    print(json.dumps({k: summary[k] for k in ("reward", "fail_to_pass", "collect_errors")}, indent=2))
    print(f"pass_to_pass: {len(p2p) - len(p2p_fail)}/{len(p2p)} passing")


if __name__ == "__main__":
    main()

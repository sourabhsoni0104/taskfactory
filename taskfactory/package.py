"""Stage 7: write a Harbor 0.25 task package from a validated build."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

from . import __version__
from .builder import Build
from .config import Config

TEMPLATES = Path(__file__).resolve().parent / "templates"


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def render_dockerfile(cfg: Config) -> str:
    t = (TEMPLATES / "Dockerfile").read_text()
    return t.format(python_image=cfg.env["python_image"], repo_name=cfg.repo["name"], base_ref=cfg.repo["base_ref"],
                    base_commit=cfg.base_commit, repo_url=cfg.repo["url"], pytest_version=cfg.env["pytest_version"],
                    tests_dir=cfg.repo["tests_dir"])


def collect_command(cfg: Config) -> str:
    excludes = " ".join(f"':(exclude){p}'" for p in ("**/__pycache__/**", "*.egg-info/**", ".pytest_cache/**"))
    return ("mkdir -p /logs/artifacts && cd /app && git add -A && "
            f"git diff --cached --binary {cfg.base_commit} -- . {excludes} > /logs/artifacts/agent.patch")


def render_task_toml(cfg: Config, b: Build) -> str:
    idea = b.idea
    title = idea.get("title", b.task_id)
    kw = [cfg.key, "python", "feature-development", b.arch.key]
    mut = b.mutation or {}
    org = cfg.package.get("org", "taskfactory")
    author = cfg.package.get("author", "taskfactory")
    lines = [
        'schema_version = "1.4"',
        "",
        "[task]",
        f"name = {_toml_str(org + '/' + b.task_id)}",
        'version = "1.0.0"',
        f"description = {_toml_str(title)}",
        f"authors = [{{ name = {_toml_str(author)} }}]",
        f"keywords = {json.dumps(kw)}",
        "",
        "[metadata]",
        f"repo = {_toml_str(cfg.repo['name'])}",
        f"repo_url = {_toml_str(cfg.repo['url'].removesuffix('.git'))}",
        f"base_commit = {_toml_str(cfg.base_commit)}",
        f"base_ref = {_toml_str(cfg.repo['base_ref'])}",
        f"license = {_toml_str(cfg.repo['license'])}",
        f"language = {_toml_str(cfg.repo['language'])}",
        'test_runner = "pytest"',
        'task_type = "feature-development"',
        f"feature_kind = {_toml_str(str(idea.get('kind', 'new-feature')))}",
        f"archetype = {_toml_str(b.arch.key)}",
        f"difficulty = {_toml_str(str(idea.get('difficulty', 'medium')))}",
        f"fail_to_pass_count = {len(b.f2p)}",
        f"pass_to_pass_count = {len(b.p2p)}",
        f"mutation_score = {mut.get('score') if mut.get('score') is not None else 0.0}",
        *([f"solved_from_statement = {str(b.fairness.get('solved', False)).lower()}"] if b.fairness else []),
        f"generator = {_toml_str(f'taskfactory {__version__}')}",
        f"generated_on = {_toml_str(date.today().isoformat())}",
        "",
        "[verifier]",
        "timeout_sec = 900.0",
        '# Grade in a fresh container built from environment/ (pristine base commit).',
        'environment_mode = "separate"',
        "",
        "# Snapshot the agent's repository changes as a patch; Harbor carries /logs/artifacts",
        "# into the verifier container, where tests/test.sh applies it.",
        "[[verifier.collect]]",
        f"command = {_toml_str(collect_command(cfg))}",
        "timeout_sec = 120.0",
        "",
        "[agent]",
        "timeout_sec = 3600.0",
        "",
        "[environment]",
        "build_timeout_sec = 1200.0",
        "cpus = 2",
        "memory_mb = 4096",
        'workdir = "/app"',
        "",
    ]
    return "\n".join(lines)


def write_package(cfg: Config, b: Build, out_root: Path) -> Path:
    d = out_root / b.task_id
    if d.exists():
        shutil.rmtree(d)
    (d / "environment").mkdir(parents=True)
    (d / "solution").mkdir()
    (d / "tests" / "files").mkdir(parents=True)

    (d / "instruction.md").write_text(b.instruction.rstrip() + "\n")
    (d / "task.toml").write_text(render_task_toml(cfg, b))
    (d / "environment" / "Dockerfile").write_text(render_dockerfile(cfg))

    (d / "solution" / "solution.patch").write_text(b.solution_patch)
    shutil.copyfile(TEMPLATES / "solve.sh", d / "solution" / "solve.sh")

    tdir = d / "tests"
    shutil.copyfile(TEMPLATES / "test.sh", tdir / "test.sh")
    shutil.copyfile(TEMPLATES / "run_tests.py", tdir / "run_tests.py")
    shutil.copyfile(TEMPLATES / "tf_outcomes.py", tdir / "tf_outcomes.py")
    dst = tdir / "files" / b.test_path
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(b.tests)
    (tdir / "fail_to_pass.json").write_text(json.dumps(b.f2p, indent=1) + "\n")
    (tdir / "pass_to_pass.json").write_text(json.dumps(b.p2p, indent=1) + "\n")
    (tdir / "task_meta.json").write_text(json.dumps({
        "task_id": b.task_id,
        "base_commit": cfg.base_commit,
        "tests_dir": cfg.repo["tests_dir"],
        "restore_paths": [cfg.repo["tests_dir"], "pyproject.toml"],
        "feature_test_files": [b.test_path],
    }, indent=1) + "\n")
    test_patch = _new_file_patch(b.test_path, b.tests)
    (tdir / "test.patch").write_text(test_patch)
    for p in (tdir / "test.sh", d / "solution" / "solve.sh"):
        p.chmod(0o755)

    (d / "README.md").write_text(_readme(cfg, b))
    return d


def _new_file_patch(path: str, content: str) -> str:
    lines = content.splitlines()
    head = [f"diff --git a/{path} b/{path}", "new file mode 100644", "--- /dev/null", f"+++ b/{path}",
            f"@@ -0,0 +1,{len(lines)} @@"]
    return "\n".join(head + ["+" + l for l in lines]) + "\n"


def _readme(cfg: Config, b: Build) -> str:
    s = b.stats
    mut = b.mutation or {}
    rev = (b.audit or {}).get("review", {}) if isinstance(b.audit, dict) else {}
    return f"""# {b.idea.get('title', b.task_id)}

Generated by taskfactory from `{cfg.repo['name']}` at `{cfg.repo['base_ref']}`
(`{cfg.base_commit}`). Archetype: `{b.arch.key}`.

| check | result |
|---|---|
| fail_to_pass tests | {len(b.f2p)} |
| pass_to_pass tests | {len(b.p2p)} |
| simulated nop reward (docker) | {s.get('sim_nop_reward')} |
| simulated oracle reward (docker, repeated) | {s.get('sim_oracle_reward')} |
| mutation score | {mut.get('score')} ({mut.get('killed')}/{mut.get('evaluated')} mutants killed) |
| solved independently from the statement | {b.fairness.get('solved', 'not checked')} |
| review: realism / clarity | {rev.get('realism')} / {rev.get('clarity')} |

Layout: `instruction.md` (the only file the solver sees), `solution/solution.patch`
applied by `solution/solve.sh`, hidden tests in `tests/files/`, SWE-bench style
`tests/fail_to_pass.json` and `tests/pass_to_pass.json`, verifier `tests/test.sh`.
"""

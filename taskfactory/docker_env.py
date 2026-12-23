"""Run the verifier inside the task's Docker image to classify tests exactly as Harbor will see them.

Local runs (macOS/Linux venv) drive the fast inner loop; the final fail_to_pass
and pass_to_pass lists come from this module so platform differences (a test
skipped on one OS but not the other) never leak into a package.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import Config
from .log import log
from .package import render_dockerfile

TEMPLATES = Path(__file__).resolve().parent / "templates"


def docker_ok() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class DockerEnv:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.tag = f"taskfactory/{cfg.repo['name'].split('/')[-1]}-env:{cfg.base_commit[:12]}"
        self._built = False

    def build(self) -> str:
        if self._built:
            return self.tag
        have = subprocess.run(["docker", "image", "inspect", self.tag], capture_output=True).returncode == 0
        if not have:
            with tempfile.TemporaryDirectory(prefix="tf-env-") as d:
                (Path(d) / "Dockerfile").write_text(render_dockerfile(self.cfg))
                log.info("building %s", self.tag)
                proc = subprocess.run(["docker", "build", "-q", "-t", self.tag, d], capture_output=True, text=True,
                                      timeout=1800)
                if proc.returncode != 0:
                    raise RuntimeError(f"docker build failed:\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}")
        self._built = True
        return self.tag

    def outcomes(self, *, solution_patch: str | None, test_files: dict[str, str], timeout: float = 900) -> dict:
        """Apply the patch + hidden tests in a fresh container and return per-test outcomes."""
        tag = self.build()
        # bind-mount sources must live where the Docker VM can see them (Colima shares $HOME only)
        tmp_root = self.cfg.workdir / "tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="tf-run-", dir=tmp_root) as d:
            root = Path(d)
            tdir = root / "tests"
            (tdir / "files").mkdir(parents=True)
            for name in ("run_tests.py", "tf_outcomes.py"):
                shutil.copyfile(TEMPLATES / name, tdir / name)
            for rel, content in test_files.items():
                p = tdir / "files" / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content)
            (tdir / "fail_to_pass.json").write_text("[]")
            (tdir / "pass_to_pass.json").write_text("[]")
            (tdir / "task_meta.json").write_text(json.dumps({
                "base_commit": self.cfg.base_commit, "tests_dir": self.cfg.repo["tests_dir"],
                "restore_paths": [self.cfg.repo["tests_dir"], "pyproject.toml"]}))
            (root / "solution.patch").write_text(solution_patch or "")
            logs = root / "logs"
            logs.mkdir()
            script = ("set -e; cd /app; if [ -s /tf/solution.patch ]; then git apply --whitespace=nowarn /tf/solution.patch; fi; "
                      "python3 /tf/tests/run_tests.py > /dev/null")
            cmd = ["docker", "run", "--rm", "--network", "none", "-v", f"{root}:/tf:ro", "-v", f"{logs}:/logs/verifier",
                   "-e", "TF_LOG_DIR=/logs/verifier", tag, "bash", "-c", script]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            out_json = logs / "outcomes.json"
            if proc.returncode != 0 or not out_json.is_file():
                raise RuntimeError(f"docker verifier run failed ({proc.returncode}): {proc.stderr[-2000:]}")
            data = json.loads(out_json.read_text())
            data["pytest_log_tail"] = (logs / "pytest.log").read_text()[-1500:] if (logs / "pytest.log").is_file() else ""
            return data

"""Repository setup: clone, pinned base worktree, test venv, per-task workspaces."""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from pathlib import Path

from .config import Config
from .log import log


def sh(cmd: list[str] | str, cwd: Path | None = None, check: bool = True, env: dict | None = None,
       timeout: float | None = None, capture: bool = True) -> subprocess.CompletedProcess:
    shell = isinstance(cmd, str)
    res = subprocess.run(cmd, cwd=cwd, shell=shell, env=env, timeout=timeout,
                         capture_output=capture, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"command failed ({res.returncode}): {cmd}\n{res.stdout[-2000:]}\n{res.stderr[-2000:]}")
    return res


def git(args: list[str], cwd: Path, check: bool = True) -> str:
    return sh(["git", *args], cwd=cwd, check=check).stdout


def ensure_upstream(cfg: Config) -> Path:
    up = cfg.upstream_dir
    if not (up / ".git").exists():
        up.parent.mkdir(parents=True, exist_ok=True)
        log.info("cloning %s", cfg.repo["url"])
        sh(["git", "clone", "--quiet", cfg.repo["url"], str(up)])
    else:
        git(["fetch", "--quiet", "--tags", "origin"], up, check=False)
    resolved = git(["rev-parse", f"{cfg.base_commit}^{{commit}}"], up).strip()
    if resolved != cfg.base_commit:
        raise RuntimeError(f"base commit mismatch: {resolved} != {cfg.base_commit}")
    tag_commit = git(["rev-list", "-n1", cfg.repo["base_ref"]], up, check=False).strip()
    if tag_commit and tag_commit != cfg.base_commit:
        raise RuntimeError(f"tag {cfg.repo['base_ref']} points at {tag_commit}, config says {cfg.base_commit}")
    return up


def ensure_base(cfg: Config) -> Path:
    ensure_upstream(cfg)
    base = cfg.base_dir
    if not base.exists():
        git(["worktree", "add", "--detach", "--quiet", str(base), cfg.base_commit], cfg.upstream_dir)
    head = git(["rev-parse", "HEAD"], base).strip()
    if head != cfg.base_commit:
        git(["checkout", "--quiet", "--detach", cfg.base_commit], base)
    return base


def find_python() -> str:
    for cand in ("python3.12", "python3.13", "python3.11", sys.executable):
        if shutil.which(cand) or Path(cand).exists():
            return shutil.which(cand) or cand
    return sys.executable


def ensure_venv(cfg: Config) -> Path:
    """A venv holding pytest only. The code under test comes from PYTHONPATH=<workspace>/src."""
    venv = cfg.venv_dir
    py = venv / "bin" / "python"
    if not py.exists():
        log.info("creating test venv at %s", venv)
        sh([find_python(), "-m", "venv", str(venv)])
        sh([str(py), "-m", "pip", "install", "--quiet", f"pytest=={cfg.env['pytest_version']}"])
    # Install the base checkout so package metadata (importlib.metadata.version) exists; the code under test
    # still comes from PYTHONPATH=<workspace>/src, which precedes site-packages on sys.path.
    marker = venv / ".tf-base-installed"
    if not marker.is_file() or marker.read_text().strip() != cfg.base_commit:
        sh([str(py), "-m", "pip", "install", "--quiet", "--no-deps", "-e", str(cfg.base_dir)])
        marker.write_text(cfg.base_commit + "\n")
    return py


_WORKTREE_LOCK = threading.Lock()  # worktree add/remove/prune touch shared repository metadata


def new_workspace(cfg: Config, task_id: str) -> Path:
    """A fresh detached worktree at the base commit for one task build."""
    ws = cfg.builds_dir / task_id / "repo"
    with _WORKTREE_LOCK:
        if ws.exists():
            git(["worktree", "remove", "--force", str(ws)], cfg.upstream_dir, check=False)
            shutil.rmtree(ws, ignore_errors=True)
        ws.parent.mkdir(parents=True, exist_ok=True)
        git(["worktree", "prune"], cfg.upstream_dir, check=False)
        git(["worktree", "add", "--detach", "--quiet", str(ws), cfg.base_commit], cfg.upstream_dir)
    return ws


def reset_workspace(ws: Path, base_commit: str) -> None:
    git(["checkout", "--quiet", "--force", base_commit, "--", "."], ws)
    git(["clean", "-fdq"], ws)


def apply_patch(ws: Path, patch: str) -> None:
    if not patch.strip():
        return
    p = ws / ".tf_patch.diff"
    p.write_text(patch)
    try:
        sh(["git", "apply", "--whitespace=nowarn", str(p)], cwd=ws)
    finally:
        p.unlink(missing_ok=True)


def diff_paths(ws: Path, paths: list[str]) -> str:
    """Unified diff of working-tree changes (tracked and untracked) under paths."""
    git(["add", "--intent-to-add", "--", *paths], ws, check=False)
    out = git(["diff", "--no-color", "--binary", "HEAD", "--", *paths], ws)
    git(["reset", "--quiet", "--", *paths], ws, check=False)
    return out


def write_files(ws: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)


def upstream_files(cfg: Config) -> dict[str, str]:
    """Source files and changelog at the upstream branch tip, for the novelty gate."""
    up = cfg.upstream_dir
    ref = cfg.repo.get("upstream_branch", "origin/main")
    names = git(["ls-tree", "-r", "--name-only", ref], up).split()
    src = cfg.repo["source_dir"].rstrip("/") + "/"
    keep = [f for f in names if (f.startswith(src) and f.endswith(".py")) or f == cfg.repo["changelog"]]
    out = {}
    for f in keep:
        try:
            out[f] = git(["show", f"{ref}:{f}"], up)
        except RuntimeError:
            continue
    return out

"""Configuration loading: config/factory.toml, one repos/*.toml profile and an optional .env file."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "factory.toml"
REPOS_DIR = ROOT / "repos"


_SECRET = re.compile(r"(?:^|_)(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIALS)$", re.I)


def child_env(**extra: str) -> dict[str, str]:
    """Environment for subprocesses that execute model-written code: ours, minus anything that looks like a credential."""
    env = {k: v for k, v in os.environ.items() if not _SECRET.search(k)}
    env.update(extra)
    return env


def rel(path: Path | str) -> str:
    """Path relative to the project root when inside it, so evidence files carry no machine-specific paths."""
    p = Path(path)
    return p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else str(p)


def load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines into os.environ without overriding existing values."""
    if not path.is_file():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class Config:
    raw: dict[str, Any]
    path: Path
    key: str
    workdir: Path

    @property
    def repo(self) -> dict[str, Any]:
        return self.raw["repo"]

    @property
    def env(self) -> dict[str, Any]:
        return self.raw["environment"]

    @property
    def llm(self) -> dict[str, Any]:
        return self.raw["llm"]

    @property
    def factory(self) -> dict[str, Any]:
        return self.raw["factory"]

    @property
    def prompts(self) -> dict[str, str]:
        return self.raw["prompts"]

    @property
    def package(self) -> dict[str, Any]:
        return self.raw.get("package", {})

    @property
    def base_commit(self) -> str:
        return self.repo["base_commit"]

    @property
    def upstream_dir(self) -> Path:
        return self.workdir / "repo-upstream"

    @property
    def base_dir(self) -> Path:
        return self.workdir / "repo-base"

    @property
    def venv_dir(self) -> Path:
        return self.workdir / "venv"

    @property
    def builds_dir(self) -> Path:
        return self.workdir / "builds"

    @property
    def ledger_path(self) -> Path:
        return self.workdir / "ledger.json"


def profile_keys() -> list[str]:
    return sorted(p.stem for p in REPOS_DIR.glob("*.toml"))


def load_config(path: Path | None = None, repo: str | None = None) -> Config:
    """Shared settings plus one repository profile (repos/<repo>.toml)."""
    load_dotenv(ROOT / ".env")
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    raw = tomllib.loads(cfg_path.read_text())
    key = repo or raw["default_repo"]
    if key not in profile_keys():
        raise SystemExit(f"unknown repository {key!r}; available profiles: {', '.join(profile_keys())}")
    raw.update(tomllib.loads((REPOS_DIR / f"{key}.toml").read_text()))
    workroot = Path(os.environ.get("TF_WORKDIR") or ROOT / "work").resolve()
    return Config(raw=raw, path=cfg_path, key=key, workdir=workroot / key)


def config_for_task(task_dir: Path, path: Path | None = None) -> Config:
    """The profile a package was generated from, matched on the repository named in its task.toml."""
    name = tomllib.loads((task_dir / "task.toml").read_text())["metadata"]["repo"]
    for key in profile_keys():
        cfg = load_config(path, key)
        if cfg.repo["name"] == name:
            return cfg
    raise SystemExit(f"{task_dir.name}: no profile in repos/ for {name}")

"""Configuration loading: config/factory.toml plus an optional .env file."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "factory.toml"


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
    workdir: Path = field(default_factory=lambda: ROOT / "work")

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


def load_config(path: Path | None = None) -> Config:
    load_dotenv(ROOT / ".env")
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    raw = tomllib.loads(cfg_path.read_text())
    cfg = Config(raw=raw, path=cfg_path)
    if os.environ.get("TF_WORKDIR"):
        cfg.workdir = Path(os.environ["TF_WORKDIR"]).resolve()
    return cfg

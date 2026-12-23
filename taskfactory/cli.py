"""Command-line entry point: `python -m taskfactory <command>`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import ROOT, config_for_task, load_config, profile_keys
from .log import setup_logging


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="taskfactory", description="Generate Harbor feature-development tasks from a repository.")
    ap.add_argument("--config", type=Path, default=None, help="factory.toml (default: config/factory.toml)")
    ap.add_argument("--repo", default=None, metavar="NAME", help=f"target repository profile: {', '.join(profile_keys())}")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("setup", help="clone the repo, pin the base commit, create the test venv, verify the base suite")

    r = sub.add_parser("run", help="generate validated task packages")
    r.add_argument("-n", "--count", type=int, default=None, help="tasks to produce (default: factory.tasks_per_run)")
    r.add_argument("--archetypes", default="", help="comma-separated archetype keys to draw from")
    r.add_argument("--no-harbor", action="store_true", help="skip the Docker/Harbor nop+oracle matrix")
    r.add_argument("--offline", action="store_true", help="replay cached model answers only")
    r.add_argument("-w", "--workers", type=int, default=None, help="slots built in parallel (default: factory.workers)")

    r.add_argument("--providers", default="", help="comma-separated model providers, in order of preference")

    v = sub.add_parser("validate", help="run the Harbor nop/oracle matrix on existing packages")
    v.add_argument("tasks", nargs="*", type=Path)

    lv = sub.add_parser("revalidate", help="model-free local re-check: reward simulation + mutation testing")
    lv.add_argument("tasks", nargs="*", type=Path)
    lv.add_argument("--no-mutation", action="store_true")

    s = sub.add_parser("solve", help="let a model attempt tasks from the statement alone and grade the result")
    s.add_argument("tasks", nargs="*", type=Path)
    s.add_argument("-k", "--attempts", type=int, default=1)
    s.add_argument("--providers", default="", help="comma-separated model providers, in order of preference")

    sub.add_parser("archetypes", help="list the variation archetypes")
    sub.add_parser("report", help="aggregate evidence into evidence/REPORT.md")

    args = ap.parse_args(argv)
    cfg = load_config(args.config, args.repo)
    providers = [p.strip() for p in getattr(args, "providers", "").split(",") if p.strip()] or None
    (ROOT / "evidence").mkdir(exist_ok=True)
    setup_logging(args.verbose, logfile=str(ROOT / "evidence" / "factory.log"))

    from . import factory

    def task_dirs(given: list[Path]) -> list[Path]:
        if given:
            dirs = [p.resolve() for p in given]
            if missing := [str(p) for p in dirs if not (p / "task.toml").is_file()]:
                raise SystemExit(f"not a task package (no task.toml): {', '.join(missing)}")
            return dirs
        found = sorted(p.parent for p in (ROOT / "tasks").glob("*/task.toml"))
        return [d for d in found if args.repo is None or config_for_task(d).key == args.repo]

    if args.cmd == "setup":
        print(json.dumps(factory.setup(cfg), indent=2))
    elif args.cmd == "run":
        only = [a.strip() for a in args.archetypes.split(",") if a.strip()] or None
        n = args.count if args.count is not None else int(cfg.factory.get("tasks_per_run", 5))
        out = factory.run(cfg, n, only=only, harbor=not args.no_harbor, offline=args.offline, workers=args.workers,
                          providers=providers)
        print(json.dumps({k: out[k] for k in ("produced", "failures", "llm_usage", "seconds")}, indent=2, default=str))
    elif args.cmd == "validate":
        res = factory.harbor_validate(task_dirs(args.tasks))
        print(json.dumps({k: {a: (r.get("agents", {}).get(a, {}) or {}).get("reward") for a in ("nop", "oracle")} | {"status": r.get("status")}
                          for k, r in res.items()}, indent=2))
        return 0 if all(r.get("status") == "pass" for r in res.values()) else 1
    elif args.cmd == "revalidate":
        allres = [factory.revalidate_local(config_for_task(d, args.config), d, mutation=not args.no_mutation) for d in task_dirs(args.tasks)]
        print(json.dumps([{"task": r["task_id"], "nop": r["nop"]["reward"], "oracle": r["oracle"]["reward"],
                           "mutation": (r.get("mutation") or {}).get("score")} for r in allres], indent=2))
        return 0 if all(r["nop"]["reward"] == 0.0 and r["oracle"]["reward"] == 1.0 for r in allres) else 1
    elif args.cmd == "solve":
        pairs = [(config_for_task(d, args.config), d) for d in task_dirs(args.tasks)]
        res = factory.solve_tasks(pairs, args.attempts, providers)
        print(json.dumps([{k: r[k] for k in ("task_id", "attempts", "solved", "mean_reward")} for r in res], indent=2))
        return 0 if all(r["attempts"] for r in res) else 1
    elif args.cmd == "archetypes":
        from .archetypes import archetypes_for
        for a in archetypes_for(cfg):
            print(f"{a.key:18s} {a.title}  ->  {', '.join(a.files)}")
    elif args.cmd == "report":
        from .report import write_report
        print(write_report())
    return 0


if __name__ == "__main__":
    sys.exit(main())

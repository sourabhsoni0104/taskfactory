"""Independent solve attempts: can a model complete a task from its statement alone?

The reference solution proves that a task is possible, but it was repaired together with the hidden tests. A
fresh attempt sees only what a solver would be allowed to see (`instruction.md` and source at the base commit),
never the tests or the reference patch, so a full reward shows that the statement is sufficient. The solve rate
is also a rough difficulty signal. The factory runs the same check while building a task (see Builder.fairness).
Zero solves means "hard or underspecified", which is worth a human look.

Each attempt is one model answer (plus up to two retries if its edits do not apply), without tool use or test
feedback. An agent that can explore the repository and run code should do better.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from pathlib import Path

from .archetypes import Archetype, archetypes_for
from .config import Config
from .edits import EditError, apply_edits, parse_edits
from .llm import LLM, LLMError
from .log import log
from .prompts import IMPLEMENT_SYSTEM, IMPLEMENT_USER
from .repo import diff_paths, ensure_base, ensure_venv, new_workspace, reset_workspace
from .repomap import RepoMap
from .runner import failure_report, run_state


def solver_system(cfg: Config) -> str:
    return IMPLEMENT_SYSTEM.format(helpers=cfg.prompts["helpers"])


def solver_prompt(cfg: Config, llm: LLM, instruction: str, outline: Callable[[int], str],
                  excerpts: Callable[[int], str], feedback: str = "") -> str:
    """The implementation prompt, sized for the provider that will answer. The callables take a character budget;
    feedback on a previous answer is appended and paid for out of that budget."""
    room = llm.char_budget("code") - len(solver_system(cfg)) - len(IMPLEMENT_USER) - len(instruction) - len(feedback) - 400
    out = outline(min(2500, max(800, room // 5)))
    return IMPLEMENT_USER.format(instruction=instruction, excerpts=excerpts(max(2500, room - len(out))), outline=out) + feedback


def independent_patch(cfg: Config, llm: LLM, ws: Path, repomap: RepoMap, arch: Archetype, instruction: str,
                      salt: str) -> tuple[str, str]:
    """A solution written from the statement and the base source only: (patch, model)."""
    src = cfg.repo["source_dir"].rstrip("/") + "/"
    files = [f for f in arch.files if f in repomap.files]

    def outline(n: int) -> str:
        return "\n\n".join(repomap.outline(f, n // max(1, len(files))) for f in files)

    feedback = ""
    for retry in range(3):
        meta: dict = {}
        user = solver_prompt(cfg, llm, instruction, outline, lambda n: repomap.excerpts_for(list(arch.anchors), n, files),
                             feedback)
        text = llm.chat("code", solver_system(cfg), user, temperature=0.7, salt=f"{salt}-{retry}", meta=meta)
        reset_workspace(ws, cfg.base_commit)
        try:
            edits = parse_edits(text)
            if not edits:
                raise EditError("no edit blocks found in the answer")
            apply_edits(ws, edits, allowed=lambda p: p.startswith(src) and p.endswith(".py"))
            return diff_paths(ws, [src]), meta["model"]
        except EditError as exc:
            feedback = f"\n\nYour previous edit blocks could not be applied: {exc}\nAnswer again with all edit blocks."
    raise EditError("edits could not be applied")


def solve(cfg: Config, llm: LLM, task_dir: Path, attempts: int = 1) -> dict:
    from .factory import host_skips, load_package, score

    ensure_base(cfg)
    py = ensure_venv(cfg)
    pkg = load_package(task_dir)
    ws = new_workspace(cfg, f"_solve-{task_dir.name}")
    base = run_state(cfg, ws, py, solution_patch=None, test_files=None)
    skips = host_skips(base.results, pkg["p2p"])

    area = tomllib.loads((task_dir / "task.toml").read_text())["metadata"]["archetype"]
    arch = next(a for a in archetypes_for(cfg) if a.key == area)
    repomap = RepoMap(cfg.base_dir, cfg.repo["source_dir"])
    instruction = (task_dir / "instruction.md").read_text()

    runs = []
    for i in range(attempts):
        try:
            patch, model = independent_patch(cfg, llm, ws, repomap, arch, instruction, f"solve{i}")
        except LLMError as exc:  # no answer says nothing about the task, so it is not counted as an attempt
            log.warning("solve %s #%d: no model answer: %s", task_dir.name, i + 1, str(exc)[:200])
            continue
        except EditError as exc:
            runs.append({"reward": 0.0, "error": str(exc)})
            continue
        res = run_state(cfg, ws, py, solution_patch=patch, test_files=pkg["test_files"])
        result = score(res.results, pkg["f2p"], pkg["p2p"], skips)
        result["failing"] = failing = [n for n in pkg["f2p"] if not res.passed(n)]
        if failing:
            result["why"] = failure_report(res, failing, 2500)
        runs.append({"model": model, "patch_lines": patch.count("\n"), **result})
        log.info("solve %s #%d by %s: reward %.2f (%d/%d hidden tests)", task_dir.name, i + 1, model, result["reward"],
                 result["f2p_passed"], result["f2p_total"])
    return {"task_id": task_dir.name, "attempts": len(runs), "solved": sum(r["reward"] == 1.0 for r in runs),
            "mean_reward": round(sum(r["reward"] for r in runs) / len(runs), 3) if runs else None, "runs": runs}

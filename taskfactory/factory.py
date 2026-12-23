"""Pipeline orchestration: setup, the continuous generation loop, re-validation, reporting."""

from __future__ import annotations

import json
import re
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .archetypes import plan_slots
from .builder import Build, Builder, BuildFailed
from .config import ROOT, Config
from .docker_env import DockerEnv, docker_ok
from .harbor_check import run_matrix
from .ideate import NoveltyContext, build_novelty_context, ideate
from .llm import LLM, LLMError
from .log import log
from .mutation import run_mutation
from .package import write_package
from .repo import ensure_base, ensure_venv, new_workspace, upstream_files
from .repomap import RepoMap
from .runner import PASSING, run_state
from .solve import solve

TASKS_DIR = ROOT / "tasks"
EVIDENCE_DIR = ROOT / "evidence"


def _jdump(obj, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, default=str) + "\n")


def load_ledger(cfg: Config) -> list[dict]:
    p = cfg.ledger_path
    return json.loads(p.read_text()) if p.is_file() else []


def save_ledger(cfg: Config, ledger: list[dict]) -> None:
    _jdump(ledger, cfg.ledger_path)


# ---------------------------------------------------------------- setup
def setup(cfg: Config) -> dict:
    ensure_base(cfg)
    py = ensure_venv(cfg)
    log.info("running the base test suite at %s", cfg.base_commit)
    ws = new_workspace(cfg, "_base-check")
    res = run_state(cfg, ws, py, solution_patch=None, test_files=None)
    counts: dict[str, int] = {}
    for v in res.results.values():
        counts[v] = counts.get(v, 0) + 1
    failing = [n for n, v in res.results.items() if v in ("failed", "error")]
    report = {"repo": cfg.repo["name"], "base_ref": cfg.repo["base_ref"], "base_commit": cfg.base_commit,
              "counts": counts, "failing": failing, "collect_errors": res.collect_errors,
              "seconds": round(res.seconds, 1), "ok": not failing and not res.collect_errors}
    _jdump(report, EVIDENCE_DIR / "base_suite" / f"{cfg.key}.json")
    log.info("base suite: %s in %.1fs -> %s", counts, res.seconds, "OK" if report["ok"] else "FAILING")
    if not report["ok"]:
        raise SystemExit("base commit does not pass its own test suite; pick another commit")
    return report


# ----------------------------------------------------------------- run
def _task_id(slug: str, existing: set[str], prefix: str) -> str:
    base = f"{prefix}-" + re.sub(r"[^a-z0-9-]+", "-", slug.lower()).strip("-")[:40].strip("-")
    tid, i = base, 2
    while tid in existing:
        tid, i = f"{base}-{i}", i + 1
    return tid


def build_evidence(b: Build) -> dict:
    return {"task_id": b.task_id, "archetype": b.arch.key, "idea": b.idea, "test_path": b.test_path,
            "stats": b.stats, "mutation": b.mutation, "audit": b.audit, "fairness": b.fairness, "examples": b.audit_examples, "events": b.events,
            "fail_to_pass": b.f2p, "base_new_tests_passing": b.base_new_passing}


def run(cfg: Config, count: int, only: list[str] | None = None, harbor: bool = True, offline: bool = False,
        workers: int | None = None, providers: list[str] | None = None) -> dict:
    t_start = time.time()
    try:  # reject a bad --count or --archetypes before the slow setup
        plan_slots(cfg, count, {}, only)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    setup_report = setup(cfg)
    llm = LLM(cfg, offline=offline, providers=providers)
    if not llm.available and not offline:
        raise SystemExit("no model provider key found: set OPENROUTER_API_KEY or GROQ_API_KEY (see .env.example)")
    log.info("providers: %s", llm.available or "(offline cache only)")
    py = ensure_venv(cfg)
    repomap = RepoMap(cfg.base_dir, cfg.repo["source_dir"])
    ledger = load_ledger(cfg)
    ctx = build_novelty_context(cfg, repomap, upstream_files(cfg), ledger)
    docker = None
    if docker_ok():
        docker = DockerEnv(cfg)
        docker.build()
    else:
        log.warning("docker not available: fail_to_pass/pass_to_pass come from local runs only")
    builder = Builder(cfg, llm, repomap, py, docker=docker)

    used: dict[str, int] = {}
    for item in ledger:
        if item.get("status") == "accepted":
            used[item["archetype"]] = used.get(item["archetype"], 0) + 1
    slots = plan_slots(cfg, count, used, only)
    existing = {p.name for p in TASKS_DIR.glob("*") if p.is_dir()}
    produced, failures = [], []
    max_ideas = int(cfg.factory.get("max_ideas_per_slot", 4))
    lock = threading.RLock()
    snapshot = list(ledger)  # every slot starts from the same ledger: prompts do not depend on thread timing

    def record(entry: dict, slot_ctx: NoveltyContext | None = None) -> None:
        with lock:
            ledger.append(entry)
            save_ledger(cfg, ledger)
        if slot_ctx is not None:
            slot_ctx.ledger.append(entry)

    def reserve_id(slug: str) -> str:
        with lock:
            tid = _task_id(slug, existing, cfg.key)
            existing.add(tid)
            return tid

    def slot_job(arch) -> None:
        log.info("=== slot %s: %s", arch.key, arch.title)
        slot_ctx = NoveltyContext(ctx.base_ids, ctx.upstream_new_ids, ctx.upstream_changelog, list(snapshot))
        tried = 0
        for attempt in range(3):
            if tried >= max_ideas:
                break
            try:
                accepted, rejected = ideate(cfg, llm, repomap, arch, slot_ctx, n=2, attempt=attempt)
            except LLMError as exc:
                with lock:
                    failures.append({"archetype": arch.key, "stage": "ideate", "error": str(exc)[:500]})
                log.error("ideation failed: %s", exc)
                break
            for r in rejected:
                record({"status": "rejected-idea", "archetype": arch.key, "slug": r["slug"], "title": r.get("title"),
                        "new_identifiers": r.get("new_identifiers", []), "reasons": r.get("rejected_because")})
            for idea in accepted:
                if tried >= max_ideas:
                    break
                tried += 1
                tid = reserve_id(idea["slug"])
                try:
                    b = builder.build(arch, idea, tid)
                except (BuildFailed, LLMError) as exc:
                    log.warning("build %s failed: %s", tid, exc)
                    with lock:
                        failures.append({"archetype": arch.key, "task_id": tid, "title": idea.get("title"),
                                         "stage": "build", "error": str(exc)[:800]})
                    record({"status": "build-failed", "archetype": arch.key, "slug": idea["slug"],
                            "title": idea.get("title"), "new_identifiers": idea.get("new_identifiers", []),
                            "error": str(exc)[:300]}, slot_ctx)
                    continue
                except Exception:  # keep the factory alive; record the crash
                    log.error("build %s crashed:\n%s", tid, traceback.format_exc()[-1500:])
                    with lock:
                        failures.append({"archetype": arch.key, "task_id": tid, "stage": "crash",
                                         "error": traceback.format_exc()[-2000:]})
                    continue
                pkg = write_package(cfg, b, TASKS_DIR)
                ev = build_evidence(b)
                if harbor:
                    ev["harbor"] = run_matrix(pkg, EVIDENCE_DIR / "harbor-jobs")
                _jdump(ev, EVIDENCE_DIR / tid / "build.json")
                record({"status": "accepted", "archetype": arch.key, "slug": idea["slug"], "task_id": tid,
                        "title": idea.get("title"), "new_identifiers": idea.get("new_identifiers", [])}, slot_ctx)
                with lock:
                    produced.append({"task_id": tid, "archetype": arch.key, "title": idea.get("title"),
                                     "harbor": (ev.get("harbor") or {}).get("status", "skipped"), **b.stats,
                                     "mutation_score": b.mutation.get("score")})
                return
        log.warning("slot %s produced no task", arch.key)

    workers = max(1, int(workers or cfg.factory.get("workers", 1)))
    log.info("building %d slots with %d worker(s): %s", len(slots), workers, [a.key for a in slots])
    if workers == 1:
        for arch in slots:
            slot_job(arch)
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="slot") as pool:
            for fut in [pool.submit(slot_job, arch) for arch in slots]:
                fut.result()
    save_ledger(cfg, ledger)
    summary = {"repo": cfg.repo["name"], "produced": produced, "failures": failures, "llm_usage": llm.usage.as_dict(), "workers": workers,
               "providers": llm.describe(), "seconds": round(time.time() - t_start, 1),
               "base_suite": setup_report}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    _jdump(summary, EVIDENCE_DIR / "runs" / f"run-{stamp}-{cfg.key}.json")
    log.info("run finished: %d tasks, %d failures, %.0fs", len(produced), len(failures), summary["seconds"])
    return summary


# ------------------------------------------------------------ revalidate
def load_package(task_dir: Path) -> dict:
    t = task_dir / "tests"
    meta = json.loads((t / "task_meta.json").read_text())
    files = {str(p.relative_to(t / "files")): p.read_text() for p in (t / "files").rglob("*") if p.is_file()}
    return {"meta": meta, "f2p": json.loads((t / "fail_to_pass.json").read_text()),
            "p2p": json.loads((t / "pass_to_pass.json").read_text()), "test_files": files,
            "solution": (task_dir / "solution" / "solution.patch").read_text()}


def host_skips(base_results: dict[str, str], p2p: list[str]) -> set[str]:
    """Regression tests the untouched repository skips on this OS. The lists were computed in the Linux image, so
    such a skip says nothing about a solution; a test that only the solution causes to be skipped still fails."""
    return {n for n in p2p if base_results.get(n) == "skipped"}


def score(results: dict[str, str], f2p: list[str], p2p: list[str], skips: set[str] = frozenset()) -> dict:
    """The verifier's reward rule. `skips` are regression tests this OS cannot run at all."""
    p2p_fail = [n for n in p2p if n not in skips and results.get(n) not in PASSING]
    f2p_pass = [n for n in f2p if results.get(n) in PASSING]
    return {"reward": 0.0 if p2p_fail or not f2p else len(f2p_pass) / len(f2p), "f2p_passed": len(f2p_pass),
            "f2p_total": len(f2p), "p2p_failing": p2p_fail[:20], "p2p_total": len(p2p)}


def revalidate_local(cfg: Config, task_dir: Path, mutation: bool = True) -> dict:
    """Re-check a package without any model: nop/oracle reward simulation + mutation testing."""
    ensure_base(cfg)
    py = ensure_venv(cfg)
    pkg = load_package(task_dir)
    ws = new_workspace(cfg, f"_reval-{task_dir.name}")
    out: dict = {"task_id": task_dir.name}
    skips: set[str] = set()
    for name, sol in (("nop", None), ("oracle", pkg["solution"])):
        res = run_state(cfg, ws, py, solution_patch=sol, test_files=pkg["test_files"])
        if name == "nop":
            skips = host_skips(res.results, pkg["p2p"])
            out["p2p_skipped_on_this_host"] = sorted(skips)
        out[name] = {**score(res.results, pkg["f2p"], pkg["p2p"], skips), "seconds": round(res.seconds, 1)}
    if mutation:
        mut = run_mutation(cfg, ws, py, solution_patch=pkg["solution"], test_files=pkg["test_files"], f2p=pkg["f2p"],
                           max_mutants=int(cfg.factory.get("mutation_max_mutants", 40)))
        mut.pop("survivors", None)
        out["mutation"] = mut
    _jdump(out, EVIDENCE_DIR / task_dir.name / "revalidate_local.json")
    return out


def harbor_validate(task_dirs: list[Path]) -> dict:
    res = {}
    for d in task_dirs:
        res[d.name] = run_matrix(d, EVIDENCE_DIR / "harbor-jobs")
        _jdump(res[d.name], EVIDENCE_DIR / d.name / "harbor.json")
    return res


def solve_tasks(pairs: list[tuple[Config, Path]], attempts: int, providers: list[str] | None = None) -> list[dict]:
    out = []
    for cfg, d in pairs:
        res = solve(cfg, LLM(cfg, providers=providers), d, attempts)
        _jdump(res, EVIDENCE_DIR / d.name / "solve.json")
        out.append(res)
    return out

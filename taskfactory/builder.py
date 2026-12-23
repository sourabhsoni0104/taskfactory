"""Stage 2-6: turn one accepted idea into a validated task (instruction, solution, tests)."""

from __future__ import annotations

import ast
import json
import py_compile
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .archetypes import Archetype
from .audit import deterministic_audit
from .config import Config
from .edits import EditError, apply_edits, extract_code, parse_edits
from .examples import verify_examples
from .ideate import spec_text
from .llm import LLM, LLMError
from .log import log
from .mutation import added_lines, run_mutation, survivor_diff
from .prompts import (AUDIT_SYSTEM, AUDIT_USER, INSTRUCTION_SYSTEM, INSTRUCTION_USER, REPAIR_SYSTEM, REPAIR_USER, STRENGTHEN_USER, TESTS_SYSTEM, TESTS_USER)
from .repo import diff_paths, new_workspace, reset_workspace
from .repomap import RepoMap
from .runner import PASSING, RunResult, failure_report, run_state
from .solve import independent_patch, solver_prompt, solver_system

INSTR = "INSTRUCTION.md"


class BuildFailed(RuntimeError):
    pass


@dataclass
class Build:
    task_id: str
    arch: Archetype
    idea: dict
    ws: Path
    test_path: str
    instruction: str = ""
    tests: str = ""
    solution_patch: str = ""
    f2p: list[str] = field(default_factory=list)
    p2p: list[str] = field(default_factory=list)
    base_new_passing: list[str] = field(default_factory=list)
    mutation: dict = field(default_factory=dict)
    audit: dict = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    audit_examples: dict = field(default_factory=dict)
    fairness: dict = field(default_factory=dict)

    def event(self, stage: str, **kw) -> None:
        self.events.append({"t": round(time.time(), 1), "stage": stage, **kw})
        log.info("[%s] %s %s", self.task_id, stage, json.dumps(kw)[:300] if kw else "")


def _fit(text: str, n: int) -> str:
    """Trim text to n characters, keeping the head and the tail."""
    if len(text) <= n:
        return text
    n = max(200, n - 30)
    return text[: n * 2 // 3] + "\n... [truncated] ...\n" + text[-(n // 3):]


def _test_names(nodeids: list[str]) -> set[str]:
    return {n.split("::")[-1].split("[")[0] for n in nodeids}


def _strip_md_fence(text: str) -> str:
    t = text.strip()
    m = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```\s*$", t, re.S)
    return (m.group(1) if m else t).strip() + "\n"


def dedupe_sections(md: str) -> str:
    """Drop `## ` sections that repeat an earlier one verbatim (repair models sometimes append a second copy)."""
    parts: list[list[str]] = [[]]
    fenced = False
    for line in md.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif line.startswith("## ") and not fenced:
            parts.append([])
        parts[-1].append(line)
    seen: set[str] = set()
    kept: list[str] = []
    for lines in parts:
        key = "\n".join(l.rstrip() for l in lines).strip()
        if key and key in seen:
            continue
        seen.add(key)
        kept.extend(lines)
    return "\n".join(kept).rstrip() + "\n"


class Builder:
    def __init__(self, cfg: Config, llm: LLM, repomap: RepoMap, py: Path, docker=None):
        self.cfg = cfg
        self.docker = docker
        self.llm = llm
        self.repomap = repomap
        self.py = py
        f = cfg.factory
        self.max_rounds = int(f.get("max_repair_rounds", 5))
        self.min_f2p = int(f.get("min_fail_to_pass", 4))
        self.mut_min = float(f.get("mutation_min_score", 0.6))
        self.mut_max = int(f.get("mutation_max_mutants", 40))
        self.oracle_repeats = int(f.get("oracle_repeats", 3))
        self.fair_rounds = int(f.get("fairness_rounds", 2))
        self.src = cfg.repo["source_dir"].rstrip("/")
        self.tests_dir = cfg.repo["tests_dir"].rstrip("/")

    # ------------------------------------------------------------ helpers
    def _ctx(self, b: Build) -> dict:
        return {"repo": self.cfg.repo["name"], "base_ref": self.cfg.repo["base_ref"], "source_dir": self.src,
                "test_path": b.test_path}

    def _ask(self, role: str, system: str, make_user: Callable[[], str], **kw) -> str:
        """Ask a model; if a provider ran out of quota on the way, rebuild the prompt to fit the next one and retry."""
        budget = self.llm.char_budget(role)
        try:
            return self.llm.chat(role, system, make_user(), **kw)
        except LLMError:
            if self.llm.char_budget(role) >= budget:
                raise
            return self.llm.chat(role, system, make_user(), **kw)

    def _ws_map(self, b: Build) -> RepoMap:
        return RepoMap(b.ws, self.src)

    def _symbols_for(self, b: Build) -> list[str]:
        names = list(b.idea.get("symbols_to_modify") or []) + list(b.arch.anchors)
        if b.solution_patch:
            wm = self._ws_map(b)
            for rel, lines in added_lines(b.solution_patch).items():
                for syms in wm.symbols.values():
                    for s in syms:
                        if s.file == rel and s.kind != "class" and any(s.start <= ln <= s.end for ln in lines):
                            names.append(s.qualname)
        seen, out = set(), []
        for n in names:
            if n not in seen:
                seen.add(n)
                out.append(n)
        return out

    def _excerpts(self, b: Build, budget: int = 45000) -> str:
        return self._ws_map(b).excerpts_for(self._symbols_for(b), budget_chars=budget, files=b.arch.files)

    def _outline(self, b: Build, budget: int = 5000) -> str:
        wm = self._ws_map(b)
        files = [f for f in dict.fromkeys(list(b.idea.get("files_to_modify") or []) + list(b.arch.files)) if f in wm.files]
        files = files[:3]
        per = max(600, budget // max(1, len(files)))
        return _fit("\n\n".join(wm.outline(f, per) for f in files), budget)

    def _regions(self, b: Build, budget: int) -> str:
        """Changed regions of the current source files, verbatim, with a little context."""
        out = []
        for rel, lines in sorted(added_lines(b.solution_patch).items()):
            path = b.ws / rel
            if not path.is_file() or not lines:
                continue
            text = path.read_text().splitlines()
            ranges: list[list[int]] = []
            for ln in sorted(lines):
                if ranges and ln <= ranges[-1][1] + 6:
                    ranges[-1][1] = ln
                else:
                    ranges.append([ln, ln])
            for a, z in ranges:
                a, z = max(1, a - 3), min(len(text), z + 3)
                out.append(f"===== FILE: {rel} (lines {a}-{z}) =====")
                out.append("\n".join(text[a - 1 : z]))
        return _fit("\n".join(out), budget)

    def _tests_excerpt(self, b: Build, names: set[str] | None, budget: int) -> str:
        """Module header plus the named test functions (or just the test names)."""
        try:
            tree = ast.parse(b.tests)
        except SyntaxError:
            return _fit(b.tests, budget)
        lines = b.tests.splitlines()
        tests = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name.startswith(("test_", "Test"))]
        first = min((min([n.lineno] + [d.lineno for d in n.decorator_list]) for n in tests), default=len(lines) + 1)
        header = "\n".join(lines[: first - 1])
        parts = [_fit(header, budget // 3)]
        if names:
            for n in tests:
                if n.name in names:
                    start = min([n.lineno] + [d.lineno for d in n.decorator_list])
                    parts.append("\n".join(lines[start - 1 : n.end_lineno]))
        else:
            parts.append("# existing tests: " + ", ".join(n.name for n in tests))
        return _fit("\n\n".join(parts), budget)

    def _materialise(self, b: Build) -> None:
        """Put the current solution + tests into the workspace."""
        reset_workspace(b.ws, self.cfg.base_commit)
        from .repo import apply_patch, write_files
        apply_patch(b.ws, b.solution_patch)
        write_files(b.ws, {b.test_path: b.tests})

    def _capture(self, b: Build) -> None:
        b.solution_patch = diff_paths(b.ws, [self.src])
        tp = b.ws / b.test_path
        if tp.is_file():
            b.tests = tp.read_text()

    def _apply_model_edits(self, b: Build, text: str, allow_src: bool, allow_tests: bool, allow_instr: bool) -> list[str]:
        edits = parse_edits(text)
        if not edits:
            raise EditError("no edit blocks found in the answer")

        def allowed(path: str) -> bool:
            if path == INSTR:
                return allow_instr
            if path == b.test_path:
                return allow_tests
            if path.startswith(self.src + "/") and path.endswith(".py"):
                return allow_src
            return False

        virtual = {INSTR: b.instruction}
        self._materialise(b)
        touched = apply_edits(b.ws, edits, allowed=allowed, virtual=virtual)
        if not touched:
            raise EditError("the edits change nothing: every replacement is identical to its SEARCH section")
        for rel in touched:
            if rel.endswith(".py"):
                try:
                    py_compile.compile(str(b.ws / rel), doraise=True)
                except py_compile.PyCompileError as exc:
                    raise EditError(f"edit leaves {rel} with a syntax error: {str(exc)[-400:]}") from exc
        b.instruction = dedupe_sections(virtual[INSTR])
        self._capture(b)
        return touched

    # ------------------------------------------------------------- stages
    def write_instruction(self, b: Build) -> None:
        text = self.llm.chat("spec", INSTRUCTION_SYSTEM,
                             INSTRUCTION_USER.format(spec=spec_text(b.idea), errors=self.cfg.prompts["errors"], **self._ctx(b)), temperature=0.3)
        b.instruction = dedupe_sections(_strip_md_fence(text))
        b.event("instruction", chars=len(b.instruction))

    def implement(self, b: Build) -> None:
        def user(feedback: str) -> str:
            return solver_prompt(self.cfg, self.llm, b.instruction, lambda n: self._outline(b, n),
                                 lambda n: self._excerpts(b, n), feedback)

        feedback = ""
        for attempt in range(4):
            text = self._ask("code", solver_system(self.cfg), lambda fb=feedback: user(fb), temperature=0.2,
                             salt=f"impl{attempt}")
            try:
                touched = self._apply_model_edits(b, text, allow_src=True, allow_tests=False, allow_instr=False)
            except EditError as exc:
                b.event("implement-edit-error", attempt=attempt, error=str(exc)[:300])
                feedback = (f"\n\nYour previous edit blocks could not be applied: {exc}\n"
                            "Copy SEARCH lines exactly from the excerpts above and answer again with all edit blocks.")
                continue
            if not b.solution_patch.strip():
                feedback = "\n\nYour edits produced no change. Implement the feature."
                continue
            b.event("implemented", files=touched, patch_lines=b.solution_patch.count("\n"))
            return
        raise BuildFailed("implementation edits could not be applied")

    def write_tests(self, b: Build) -> None:
        style = self._style_example()
        user = TESTS_USER.format(instruction=b.instruction, style_example=style, min_tests=8, max_tests=14,
                                 conventions=self.cfg.prompts["tests"].strip(), **self._ctx(b))
        feedback = ""
        for attempt in range(3):
            code = extract_code(self.llm.chat("tests", TESTS_SYSTEM, user + feedback, temperature=0.3, salt=f"t{attempt}"))
            try:
                tree = ast.parse(code)
            except SyntaxError as exc:
                feedback = f"\n\nYour previous file had a syntax error: {exc}. Return the complete corrected module."
                continue
            n = sum(1 for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"))
            n += sum(1 for node in tree.body if isinstance(node, ast.ClassDef)
                     for f in node.body if isinstance(f, ast.FunctionDef) and f.name.startswith("test_"))
            if n < 4:
                feedback = f"\n\nYour previous file had only {n} tests. Write at least 8."
                continue
            b.tests = code
            b.event("tests-written", tests=n)
            return
        raise BuildFailed("could not obtain a valid test module")

    def _style_example(self) -> str:
        p = self.cfg.base_dir / self.cfg.repo["style_example"]
        text = p.read_text() if p.is_file() else ""
        return _fit("\n".join(text.splitlines()[:40]), 1200)

    # --------------------------------------------------------- validation
    def evaluate(self, b: Build, full: bool = False) -> tuple[list[str], dict]:
        """Run base+tests and oracle+tests; return (problems, details)."""
        base = run_state(self.cfg, b.ws, self.py, solution_patch=None, test_files={b.test_path: b.tests},
                         targets=None if full else [b.test_path])
        oracle = run_state(self.cfg, b.ws, self.py, solution_patch=b.solution_patch, test_files={b.test_path: b.tests})
        new_ids = sorted(n for n in oracle.results if n.startswith(b.test_path + "::"))
        problems: list[str] = []
        detail: dict = {"base": base, "oracle": oracle, "new_ids": new_ids}
        if oracle.collect_errors:
            problems.append("With the reference implementation, pytest could not collect: "
                            f"{oracle.collect_errors}\n" + failure_report(oracle, [], 4000))
        if not new_ids:
            problems.append("No tests were collected from the acceptance test file.")
        new_fail = [n for n in new_ids if not oracle.passed(n)]
        old_fail = [n for n, o in oracle.results.items() if not n.startswith(b.test_path) and o not in PASSING
                    and o != "skipped"]
        if new_fail:
            problems.append("These acceptance tests FAIL with the reference implementation applied. Decide for each "
                            "whether the implementation or the test disagrees with the statement and fix it:\n"
                            + failure_report(oracle, new_fail))
        if old_fail:
            problems.append("The implementation BREAKS existing repository tests (they must keep passing; the "
                            "feature has to be backward compatible). Fix the implementation:\n"
                            + failure_report(oracle, old_fail))
        f2p = [n for n in new_ids if oracle.passed(n) and not base.passed(n)]
        base_pass = [n for n in new_ids if base.passed(n)]
        if not new_fail and len(f2p) < self.min_f2p:
            problems.append(f"Only {len(f2p)} acceptance tests fail on the unmodified repository; at least "
                            f"{self.min_f2p} must exercise the new behaviour. Tests passing without the feature: "
                            f"{base_pass}. Strengthen the tests so they check the new behaviour.")
        detail.update(f2p=f2p, base_pass=base_pass)
        return problems, detail

    def repair(self, b: Build, problem: str, round_no: int, allow_src: bool = True, prompt: str | None = None) -> None:
        self._materialise(b)

        def default_prompt(feedback: str) -> str:
            room = self.llm.char_budget("repair") - len(feedback) - len(REPAIR_SYSTEM) - len(REPAIR_USER) - 300
            failing = _test_names(re.findall(r"(tests/[\w/]+\.py::[\w\[\]\-\.]+)", problem))
            return REPAIR_USER.format(
                instruction=_fit(b.instruction, int(room * 0.30)),
                regions=self._regions(b, int(room * 0.28)),
                tests=self._tests_excerpt(b, failing or None, int(room * 0.24)),
                problem=_fit(problem, int(room * 0.18)), **self._ctx(b))

        def user(feedback: str) -> str:
            return (prompt if prompt is not None else default_prompt(feedback)) + feedback

        feedback = ""
        for attempt in range(3):
            text = self._ask("repair", REPAIR_SYSTEM, lambda fb=feedback: user(fb), temperature=0.2,
                             salt=f"r{round_no}-{attempt}")
            try:
                touched = self._apply_model_edits(b, text, allow_src=allow_src, allow_tests=True, allow_instr=True)
                diag = text.split("DIAGNOSIS:", 1)[-1].split("FILE:", 1)[0].strip()[:400] if "DIAGNOSIS" in text else ""
                b.event("repair", round=round_no, touched=touched, diagnosis=diag)
                return
            except EditError as exc:
                b.event("repair-edit-error", round=round_no, error=str(exc)[:300])
                feedback = f"\n\nYour edit blocks could not be applied: {exc}. Answer again with corrected blocks."
        raise BuildFailed(f"repair round {round_no}: edits could not be applied")

    def converge(self, b: Build, budget: int, allow_src: bool = True) -> dict:
        for r in range(budget + 1):
            problems, detail = self.evaluate(b)
            b.event("evaluate", round=r, f2p=len(detail["f2p"]), new=len(detail["new_ids"]),
                    problems=len(problems))
            if not problems:
                return detail
            if r == budget:
                break
            b.stats["repair_rounds"] = b.stats.get("repair_rounds", 0) + 1
            self.repair(b, "\n\n".join(problems), round_no=b.stats["repair_rounds"], allow_src=allow_src)
        raise BuildFailed("did not converge: " + problems[0][:500])

    def strengthen(self, b: Build, survivors: list) -> None:
        self._materialise(b)
        descr = []
        for m in survivors[:8]:
            text = (b.ws / m.file).read_text()
            descr.append(survivor_diff(m, text))
        room = self.llm.char_budget("repair") - len(REPAIR_SYSTEM) - len(STRENGTHEN_USER) - 300
        prompt = STRENGTHEN_USER.format(instruction=_fit(b.instruction, int(room * 0.38)),
                                        tests=self._tests_excerpt(b, None, int(room * 0.27)),
                                        survivors=_fit("\n\n".join(descr), int(room * 0.33)), **self._ctx(b))
        b.stats["strengthen_rounds"] = b.stats.get("strengthen_rounds", 0) + 1
        self.repair(b, "", round_no=100 + b.stats["strengthen_rounds"], allow_src=False, prompt=prompt)

    def llm_audit(self, b: Build) -> dict:
        try:
            room = self.llm.char_budget("audit") - len(AUDIT_SYSTEM) - len(AUDIT_USER) - 200
            data = self.llm.chat_json("audit", AUDIT_SYSTEM,
                                      AUDIT_USER.format(instruction=_fit(b.instruction, int(room * 0.4)),
                                                        tests=_fit(b.tests, int(room * 0.6))), temperature=0.0)
        except LLMError as exc:
            return {"error": str(exc)[:300]}
        return data if isinstance(data, dict) else {"raw": data}

    def final_validation(self, b: Build) -> None:
        """Full-suite classification, repeated oracle runs for flakiness, reward simulation."""
        tf = {b.test_path: b.tests}
        base = run_state(self.cfg, b.ws, self.py, solution_patch=None, test_files=tf)
        oracle_runs: list[RunResult] = [run_state(self.cfg, b.ws, self.py, solution_patch=b.solution_patch, test_files=tf)
                                        for _ in range(max(1, self.oracle_repeats))]
        oracle = oracle_runs[0]
        new_ids = sorted(n for n in oracle.results if n.startswith(b.test_path + "::"))
        f2p = [n for n in new_ids if all(o.passed(n) for o in oracle_runs) and not base.passed(n)]
        flaky = sorted({n for n in oracle.results if len({o.results.get(n) for o in oracle_runs}) > 1})
        p2p = sorted(n for n, out in base.results.items()
                     if out in PASSING and all(o.passed(n) for o in oracle_runs) and n not in f2p)
        broken = [n for n, out in base.results.items() if out in PASSING and not oracle.passed(n)]
        if flaky:
            raise BuildFailed(f"flaky tests across oracle runs: {flaky[:5]}")
        if broken:
            raise BuildFailed(f"oracle breaks tests that pass at base: {broken[:5]}")
        if len(f2p) < self.min_f2p:
            raise BuildFailed(f"only {len(f2p)} fail_to_pass tests in the full-suite run")
        b.base_new_passing = [n for n in new_ids if base.passed(n)]
        b.stats.update({"local_fail_to_pass": len(f2p), "local_pass_to_pass": len(p2p),
                        "oracle_repeats": len(oracle_runs), "base_counts": _counts(base),
                        "oracle_counts": _counts(oracle), "base_suite_seconds": round(base.seconds, 1)})

        base_r: dict = base.results
        oracle_rs: list[dict] = [o.results for o in oracle_runs]
        if self.docker is not None:
            # authoritative classification in the grading image (Linux, pinned deps)
            d_base = self.docker.outcomes(solution_patch=None, test_files=tf)
            d_oracle = [self.docker.outcomes(solution_patch=b.solution_patch, test_files=tf) for _ in range(2)]
            for d in [d_base, *d_oracle]:
                if d.get("__collect_errors__") and any(e.startswith(self.tests_dir) and b.test_path not in e
                                                       for e in d["__collect_errors__"]):
                    raise BuildFailed(f"collection errors in the docker image: {d['__collect_errors__']}")
            base_r = d_base["results"]
            oracle_rs = [d["results"] for d in d_oracle]
            d_f2p = [n for n in new_ids if all(r.get(n) in PASSING for r in oracle_rs) and base_r.get(n) not in PASSING]
            d_p2p = sorted(n for n, out in base_r.items()
                           if out in PASSING and all(r.get(n) in PASSING for r in oracle_rs) and n not in d_f2p)
            d_broken = [n for n, out in base_r.items() if out in PASSING and any(r.get(n) not in PASSING for r in oracle_rs)]
            b.stats["docker"] = {
                "image": self.docker.tag, "fail_to_pass": len(d_f2p), "pass_to_pass": len(d_p2p),
                "f2p_only_local": sorted(set(f2p) - set(d_f2p)), "f2p_only_docker": sorted(set(d_f2p) - set(f2p)),
                "p2p_only_local": len(set(p2p) - set(d_p2p)), "p2p_only_docker": len(set(d_p2p) - set(p2p)),
                "base_counts": _counts_dict(base_r), "oracle_counts": _counts_dict(oracle_rs[0]),
            }
            if d_broken:
                raise BuildFailed(f"in docker the oracle breaks tests that pass at base: {d_broken[:5]}")
            f2p = [n for n in d_f2p if n in f2p]  # must hold on both platforms
            p2p = d_p2p
            if len(f2p) < self.min_f2p:
                raise BuildFailed(f"only {len(f2p)} fail_to_pass tests hold in docker")
        b.f2p, b.p2p = f2p, p2p
        ok = lambda r, n: r.get(n) in PASSING  # noqa: E731
        nop_reward = 0.0 if any(not ok(base_r, n) for n in p2p) else sum(ok(base_r, n) for n in f2p) / len(f2p)
        oracle_reward = min(
            (0.0 if any(not ok(r, n) for n in p2p) else sum(ok(r, n) for n in f2p) / len(f2p)) for r in oracle_rs)
        b.stats.update({"sim_nop_reward": nop_reward, "sim_oracle_reward": oracle_reward,
                        "fail_to_pass": len(f2p), "pass_to_pass": len(p2p),
                        "new_tests_passing_at_base": len(b.base_new_passing)})
        b.event("final-validation", f2p=len(f2p), p2p=len(p2p), nop=nop_reward, oracle=oracle_reward)
        if nop_reward != 0.0 or oracle_reward != 1.0:
            raise BuildFailed(f"local reward simulation off: nop={nop_reward} oracle={oracle_reward}")

    def _mutate(self, b: Build) -> dict:
        f2p = self.evaluate(b)[1]["f2p"]
        return run_mutation(self.cfg, b.ws, self.py, solution_patch=b.solution_patch, test_files={b.test_path: b.tests},
                            f2p=f2p, max_mutants=self.mut_max)

    def fairness(self, b: Build) -> None:
        """Have an independent attempt, written from the statement alone, face the hidden tests.

        The reference solution and the tests were repaired together, so they can agree on something the statement
        never says. An implementation that never saw either exposes that: tests it fails are either relaxed or the
        statement is made explicit. An unsolved task is kept, because it may simply be hard, but it is labelled.
        """
        ws = new_workspace(self.cfg, f"_solve-{b.task_id}")
        tf_path, history = b.test_path, []
        for r in range(self.fair_rounds + 1):
            try:
                patch, model = independent_patch(self.cfg, self.llm, ws, self.repomap, b.arch, b.instruction, f"fair{r}")
            except (LLMError, EditError) as exc:
                history.append({"error": str(exc)[:200]})
                b.event("fairness", round=r, error=str(exc)[:200])
                if isinstance(exc, LLMError):
                    break
                continue
            res = run_state(self.cfg, ws, self.py, solution_patch=patch, test_files={tf_path: b.tests}, targets=[tf_path])
            ids = self.evaluate(b)[1]["new_ids"]
            failing = [n for n in ids if not res.passed(n)]
            history.append({"model": model, "tests": len(ids), "failing": failing})
            b.event("fairness", round=r, model=model, passed=len(ids) - len(failing), tests=len(ids))
            if not failing or r == self.fair_rounds:
                break
            snapshot = (b.instruction, b.tests, b.solution_patch)
            problem = ("Another engineer implemented the feature from the task statement alone, without seeing the tests. "
                       "Their version fails the tests below. For each failure decide: if the test needs something the "
                       "statement does not say (a signature, default argument, call style, exact text or ordering), state "
                       "it in INSTRUCTION.md or relax the test. If the statement is already clear and they simply made a "
                       "mistake, leave that test alone. Do not change the implementation.\n"
                       + failure_report(res, failing, 4000))
            try:
                self.repair(b, problem, round_no=300 + r, allow_src=False)
                self.converge(b, 2, allow_src=False)
            except (BuildFailed, LLMError) as exc:
                b.event("fairness-fix-reverted", error=str(exc)[:200])
                b.instruction, b.tests, b.solution_patch = snapshot
                break
        b.fairness = {"solved": any("failing" in h and not h["failing"] for h in history), "attempts": history}

    # --------------------------------------------------------------- main
    def build(self, arch: Archetype, idea: dict, task_id: str) -> Build:
        test_path = f"{self.tests_dir}/test_feature_{task_id.split('-', 1)[-1].replace('-', '_')}.py"
        ws = new_workspace(self.cfg, task_id)
        b = Build(task_id=task_id, arch=arch, idea=idea, ws=ws, test_path=test_path)
        t0 = time.time()
        b.event("start", archetype=arch.key, title=idea.get("title"))
        self.write_instruction(b)
        self.implement(b)
        self.write_tests(b)
        self.converge(b, self.max_rounds)

        # mutation-driven test strengthening
        for s_round in range(3):
            mut = self._mutate(b)
            survivors = mut.pop("survivors")
            b.mutation = mut
            b.event("mutation", round=s_round, score=mut["score"], killed=mut["killed"], evaluated=mut["evaluated"])
            if mut["score"] is None or mut["score"] >= self.mut_min or s_round == 2:
                break
            snapshot = (b.instruction, b.tests, b.solution_patch)
            try:
                self.strengthen(b, survivors)
                self.converge(b, 2, allow_src=False)
            except BuildFailed as exc:
                b.event("strengthen-reverted", error=str(exc)[:200])
                b.instruction, b.tests, b.solution_patch = snapshot
                break
        if b.mutation.get("score") is not None and b.mutation["score"] < self.mut_min:
            raise BuildFailed(f"mutation score {b.mutation['score']} below {self.mut_min}")

        # execute the instruction's examples against the reference solution; real output replaces claims
        self._materialise(b)
        corrected, ex_report = verify_examples(b.instruction, b.ws / self.cfg.repo["import_root"], self.py)
        b.stats["examples"] = {k: ex_report[k] for k in ("examples", "executed", "corrected")}
        b.audit_examples = ex_report
        if corrected != b.instruction:
            b.instruction = corrected
        b.event("examples-verified", **b.stats["examples"])

        # audit: deterministic + model review; one clarification round if needed
        for a_round in range(2):
            det = deterministic_audit(b.instruction, b.tests, b.solution_patch, self.repomap)
            rev = self.llm_audit(b)
            b.audit = {"deterministic": det, "review": rev}
            hidden = [h for h in rev.get("hidden_requirements", []) if isinstance(h, dict)] if isinstance(rev, dict) else []
            issues = det["issues"] + [f"{h.get('test')}: {h.get('issue')} -> {h.get('fix')}" for h in hidden]
            b.event("audit", round=a_round, deterministic=len(det["issues"]), hidden=len(hidden),
                    realism=rev.get("realism"), clarity=rev.get("clarity"))
            if isinstance(rev, dict) and rev.get("is_bug_fix") is True:
                raise BuildFailed("audit judged the task to be a bug fix")
            if not issues or a_round == 1:
                break
            snapshot = (b.instruction, b.tests, b.solution_patch)
            problem = ("A reviewer found that the tests rely on things the task statement does not say. Make the "
                       "statement state them explicitly (preferred) or relax the tests. Do not change the "
                       "implementation.\n- " + "\n- ".join(issues[:12]))
            try:
                self.repair(b, problem, round_no=200 + a_round, allow_src=False)
                self.converge(b, 2, allow_src=False)
            except BuildFailed as exc:
                b.event("audit-fix-reverted", error=str(exc)[:200])
                b.instruction, b.tests, b.solution_patch = snapshot
                break

        if self.fair_rounds >= 0:
            before = b.tests
            self.fairness(b)
            if b.tests != before:  # relaxed tests must still catch injected bugs
                mut = self._mutate(b)
                mut.pop("survivors")
                b.mutation = mut
                b.event("mutation", round="after-fairness", score=mut["score"], killed=mut["killed"], evaluated=mut["evaluated"])
                if mut["score"] is not None and mut["score"] < self.mut_min:
                    raise BuildFailed(f"mutation score {mut['score']} below {self.mut_min} after relaxing unfair tests")
        self.final_validation(b)
        b.stats["build_seconds"] = round(time.time() - t0, 1)
        return b


def _counts(res: RunResult) -> dict:
    return _counts_dict(res.results)


def _counts_dict(results: dict) -> dict:
    c: dict[str, int] = {}
    for v in results.values():
        c[v] = c.get(v, 0) + 1
    return c

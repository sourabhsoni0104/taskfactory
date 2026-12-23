"""Aggregate per-task evidence into evidence/REPORT.md and evidence/summary.json."""

from __future__ import annotations

import json
import re
from itertools import combinations
from pathlib import Path

from .config import ROOT, Config
from .mutation import added_lines

EVIDENCE = ROOT / "evidence"
TASKS = ROOT / "tasks"


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _touched(task_dir: Path) -> set[str]:
    """Files+functions changed by the reference patch (for the variation matrix)."""
    patch = (task_dir / "solution" / "solution.patch").read_text()
    out = set(added_lines(patch))
    for m in re.finditer(r"^@@[^@]*@@\s*(?:def|class)\s+(\w+)", patch, re.M):
        out.add("sym:" + m.group(1))
    for m in re.finditer(r"^\+\s*(?:def|class)\s+(\w+)", patch, re.M):
        out.add("sym:" + m.group(1))
    return out


def write_report(cfg: Config) -> str:
    tasks = sorted(p for p in TASKS.iterdir() if (p / "task.toml").is_file()) if TASKS.is_dir() else []
    rows, summary = [], {"repo": cfg.repo["name"], "base_ref": cfg.repo["base_ref"], "base_commit": cfg.base_commit,
                         "tasks": []}
    for t in tasks:
        ev = _load(EVIDENCE / t.name / "build.json")
        hb = _load(EVIDENCE / t.name / "harbor.json") or ev.get("harbor")
        agents = (hb or {}).get("agents", {})
        stats = ev.get("stats", {})
        mut = ev.get("mutation", {})
        audit = (ev.get("audit") or {}).get("review", {}) if isinstance(ev.get("audit"), dict) else {}
        f2p = json.loads((t / "tests" / "fail_to_pass.json").read_text())
        p2p = json.loads((t / "tests" / "pass_to_pass.json").read_text())
        patch = (t / "solution" / "solution.patch").read_text()
        added = sum(1 for l in patch.splitlines() if l.startswith("+") and not l.startswith("+++"))
        rec = {
            "task_id": t.name, "title": (ev.get("idea") or {}).get("title", ""), "archetype": ev.get("archetype"),
            "fail_to_pass": len(f2p), "pass_to_pass": len(p2p), "solution_added_lines": added,
            "mutation_score": mut.get("score"), "mutants": f"{mut.get('killed')}/{mut.get('evaluated')}",
            "harbor_nop": (agents.get("nop") or {}).get("reward"), "harbor_oracle": (agents.get("oracle") or {}).get("reward"),
            "harbor_status": (hb or {}).get("status", "not run"),
            "repair_rounds": stats.get("repair_rounds", 0), "strengthen_rounds": stats.get("strengthen_rounds", 0),
            "build_seconds": stats.get("build_seconds"), "realism": audit.get("realism"), "clarity": audit.get("clarity"),
        }
        summary["tasks"].append(rec)
        rows.append(rec)

    # variation matrix: Jaccard overlap of touched files/symbols between tasks
    touched = {t.name: _touched(t) for t in tasks}
    pairs = []
    for a, b in combinations(touched, 2):
        inter, union = touched[a] & touched[b], touched[a] | touched[b]
        pairs.append({"a": a, "b": b, "jaccard": round(len(inter) / len(union), 2) if union else 0.0})
    summary["variation_pairs"] = pairs
    archetypes = [r["archetype"] for r in rows]
    summary["distinct_archetypes"] = len(set(archetypes))

    runs = sorted((EVIDENCE / "runs").glob("run-*.json")) if (EVIDENCE / "runs").is_dir() else []
    failures, usage = [], {}
    for r in runs:
        d = _load(r)
        failures.extend(d.get("failures", []))
        usage = d.get("llm_usage", usage)
    summary["failures"] = failures
    base = _load(EVIDENCE / "base_suite.json")

    lines = [f"# Validation report: {cfg.repo['name']} @ {cfg.repo['base_ref']}", "",
             f"Base commit `{cfg.base_commit}`. Base suite: {base.get('counts')} "
             f"({'OK' if base.get('ok') else 'see base_suite.json'}).", "",
             "## Validation matrix (Harbor 0.25, Docker)", "",
             "| task | archetype | F2P | P2P | +lines | mutation | harbor nop | harbor oracle | status |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| `{r['task_id']}` | {r['archetype']} | {r['fail_to_pass']} | {r['pass_to_pass']} | "
                     f"{r['solution_added_lines']} | {r['mutation_score']} ({r['mutants']}) | {r['harbor_nop']} | "
                     f"{r['harbor_oracle']} | {r['harbor_status']} |")
    lines += ["", "Expected: nop = 0.0 (feature tests fail, regression tests pass), oracle = 1.0.", "",
              "## Task quality signals", "",
              "| task | title | repair rounds | strengthen rounds | review realism | review clarity | build s |",
              "|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| `{r['task_id']}` | {r['title']} | {r['repair_rounds']} | {r['strengthen_rounds']} | "
                     f"{r['realism']} | {r['clarity']} | {r['build_seconds']} |")
    lines += ["", "## Variation", "",
              f"{summary['distinct_archetypes']} distinct archetypes across {len(rows)} tasks. Pairwise Jaccard overlap "
              "of files and symbols touched by the reference patches (0 = disjoint):", ""]
    for pr in pairs:
        lines.append(f"- `{pr['a']}` vs `{pr['b']}`: {pr['jaccard']}")
    lines += ["", "## Failure cases (rejected automatically)", ""]
    if failures:
        for f in failures:
            lines.append(f"- [{f.get('archetype')}] {f.get('task_id', '')} {f.get('title', '')}: stage `{f.get('stage')}`: "
                         f"{str(f.get('error', ''))[:300].replace(chr(10), ' ')}")
    else:
        lines.append("- none recorded")
    lines += ["", "## Model usage (last run)", "", "```json", json.dumps(usage, indent=2), "```", ""]
    (EVIDENCE / "REPORT.md").write_text("\n".join(lines))
    (EVIDENCE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return str(EVIDENCE / "REPORT.md")

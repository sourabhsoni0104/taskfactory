"""Stage 1: feature ideation with deterministic novelty and diversity gates."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass

from .archetypes import Archetype
from .config import Config
from .llm import LLM
from .log import log
from .prompts import IDEATE_SYSTEM, IDEATE_USER
from .repomap import RepoMap

LIB_DESC = {"pallets/click": "a toolkit for composable command-line interfaces"}


def code_identifiers(text: str) -> set[str]:
    """Every identifier used in Python source: names, attributes, defs, args, keywords."""
    out: set[str] = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            out.add(node.id)
        elif isinstance(node, ast.Attribute):
            out.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.arg):
            out.add(node.arg)
        elif isinstance(node, ast.keyword) and node.arg:
            out.add(node.arg)
        elif isinstance(node, ast.alias):
            out.add((node.asname or node.name).split(".")[-1])
    return out


def _tokens(s: str) -> set[str]:
    stop = {"a", "an", "the", "to", "for", "of", "and", "or", "in", "on", "with", "add", "support", "new", "option",
            "options", "click", "allow", "command", "commands"}
    return {t for t in re.findall(r"[a-z0-9]+", s.lower()) if t not in stop and len(t) > 2}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


@dataclass
class NoveltyContext:
    base_ids: set[str]
    upstream_new_ids: set[str]     # identifiers in upstream source that do not exist at the base commit
    upstream_changelog: str
    ledger: list[dict]


def build_novelty_context(cfg: Config, repomap: RepoMap, upstream: dict[str, str], ledger: list[dict]) -> NoveltyContext:
    base_ids: set[str] = set()
    for text in repomap.files.values():
        base_ids |= code_identifiers(text)
    up_ids: set[str] = set()
    for name, text in upstream.items():
        if name.endswith(".py"):
            up_ids |= code_identifiers(text)
    return NoveltyContext(base_ids, up_ids - base_ids, upstream.get("CHANGES.md", ""), ledger)


def novelty_problems(idea: dict, ctx: NoveltyContext, arch: Archetype) -> list[str]:
    problems = []
    new_ids = [i.split(".")[-1].split("(")[0].strip() for i in idea.get("new_identifiers", []) if i]
    new_ids = [i for i in new_ids if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", i)]
    if not new_ids:
        problems.append("declares no new public identifier")
    for ident in new_ids:
        if ident in ctx.base_ids and len(ident) > 3:
            problems.append(f"identifier `{ident}` already exists in the base source")
        elif ident in ctx.upstream_new_ids:
            problems.append(f"identifier `{ident}` was added upstream after the base commit")
    files = [f for f in idea.get("files_to_modify", []) if f]
    if files and not any(f in arch.files for f in files):
        problems.append(f"touches {files}, outside archetype area {list(arch.files)}")
    if not idea.get("rules") or len(idea.get("rules", [])) < 3:
        problems.append("fewer than 3 behaviour rules")
    title_toks = _tokens(idea.get("title", "") + " " + " ".join(new_ids))
    for prev in ctx.ledger:
        sim = jaccard(title_toks, _tokens(prev.get("title", "") + " " + " ".join(prev.get("new_identifiers", []))))
        if sim >= 0.5:
            problems.append(f"too similar to earlier idea {prev.get('slug')!r} (jaccard {sim:.2f})")
    if re.search(r"\b(fix|bug|regression|crash)\b", idea.get("title", ""), re.I):
        problems.append("reads like a bug fix")
    return problems


def changelog_digest(text: str, limit_chars: int = 6000) -> str:
    if not text:
        return "(no changelog)"
    bullets = [l.strip() for l in text.splitlines() if l.strip().startswith("- ")]
    text = "\n".join(b[:160] for b in bullets[:80])
    return text[:limit_chars]


def ideate(cfg: Config, llm: LLM, repomap: RepoMap, arch: Archetype, ctx: NoveltyContext, *, n: int = 3,
           attempt: int = 0, extra_ledger: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    # prompt parts are sized to the tightest provider's per-request token limit
    """Return (accepted, rejected) candidates for one archetype slot."""
    system = IDEATE_SYSTEM.format(repo=cfg.repo["name"], lib_desc=LIB_DESC.get(cfg.repo["name"], "a library"))
    room = llm.char_budget("ideate") - len(system) - len(IDEATE_USER) - len(arch.guidance) - 300
    files = [f for f in arch.files if f in repomap.files]
    outline = "\n\n".join(repomap.outline(f, max(800, int(room * 0.28) // max(1, len(files)))) for f in files)
    ledger_items = (ctx.ledger + (extra_ledger or []))[-40:]
    ledger_txt = "\n".join(f"- {x.get('title')} ({x.get('archetype')})" for x in ledger_items)[: int(room * 0.08)] or "(none)"
    changelog = changelog_digest(ctx.upstream_changelog, limit_chars=int(room * 0.14))
    excerpts = repomap.excerpts_for(list(arch.anchors), budget_chars=max(1500, room - len(outline) - len(ledger_txt) - len(changelog)))
    user = IDEATE_USER.format(
        base_ref=cfg.repo["base_ref"], repo=cfg.repo["name"], arch_title=arch.title, arch_guidance=arch.guidance,
        arch_examples="; ".join(arch.examples), changelog=changelog, ledger=ledger_txt,
        outline=outline, excerpts=excerpts, n=n,
    )
    data = llm.chat_json("ideate", system, user, temperature=0.8, salt=f"{arch.key}-{attempt}")
    cands = data.get("candidates", data if isinstance(data, list) else [])
    accepted, rejected = [], []
    for c in cands:
        if not isinstance(c, dict):
            continue
        c["archetype"] = arch.key
        c["slug"] = re.sub(r"[^a-z0-9-]+", "-", str(c.get("slug") or c.get("title", "feature")).lower()).strip("-")[:48]
        probs = novelty_problems(c, ctx, arch)
        if probs:
            c["rejected_because"] = probs
            rejected.append(c)
            log.info("  reject %-40s %s", c["slug"], "; ".join(probs)[:160])
        else:
            accepted.append(c)
            log.info("  accept %s", c["slug"])
    order = {"medium": 0, "hard": 1, "easy": 2}
    accepted.sort(key=lambda c: order.get(str(c.get("difficulty", "medium")).lower(), 3))
    return accepted, rejected


def spec_text(idea: dict) -> str:
    keep = ("title", "summary", "motivation", "kind", "public_api", "rules", "error_messages", "examples",
            "files_to_modify")
    return json.dumps({k: idea.get(k) for k in keep if idea.get(k)}, indent=2)

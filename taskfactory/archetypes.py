"""Variation strategy: feature archetypes, read from the target repository's profile (repos/*.toml).

Each archetype names a distinct *behavioural axis* of the library, the modules
that own it, and anchor symbols whose real source is shown to the model. A run
of N tasks draws N different archetypes, so tasks differ in which part of the
library changes and in what kind of rule is added (conversion, validation,
rendering, dispatch, test tooling, ...), not just in wording.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Config


@dataclass(frozen=True)
class Archetype:
    key: str
    title: str
    files: tuple[str, ...]
    anchors: tuple[str, ...]
    guidance: str
    examples: tuple[str, ...] = field(default_factory=tuple)


def archetypes_for(cfg: Config) -> tuple[Archetype, ...]:
    return tuple(Archetype(key=a["key"], title=a["title"], files=tuple(a["files"]), anchors=tuple(a["anchors"]),
                           guidance=" ".join(a["guidance"].split()), examples=tuple(a.get("examples", ())))
                 for a in cfg.raw["archetypes"])


def plan_slots(cfg: Config, n: int, used_counts: dict[str, int], only: list[str] | None = None) -> list[Archetype]:
    """Pick n distinct archetypes, least-used first, keeping declaration order on ties."""
    every = archetypes_for(cfg)
    known = {a.key for a in every}
    if unknown := sorted(set(only or ()) - known):
        raise ValueError(f"unknown archetypes {unknown}; choose from {sorted(known)}")
    if n < 1:
        raise ValueError("count must be at least 1")
    pool = [a for a in every if not only or a.key in only]
    order = sorted(range(len(pool)), key=lambda i: (used_counts.get(pool[i].key, 0), i))
    picked = [pool[i] for i in order[:n]]
    if len(picked) < n:
        raise ValueError(f"only {len(picked)} archetypes available for {n} slots")
    return picked

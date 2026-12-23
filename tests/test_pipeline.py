"""The whole build, from idea to packaged task, on a tiny repository with a scripted model (no network, no Docker)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from taskfactory.archetypes import archetypes_for  # noqa: E402
from taskfactory.builder import Builder, BuildFailed  # noqa: E402
from taskfactory.config import Config  # noqa: E402
from taskfactory.package import write_package  # noqa: E402
from taskfactory.repomap import RepoMap  # noqa: E402

LIB = '''"""Tiny library."""

__all__ = ["double"]


def double(x, scale):
    """Twice x, scaled."""
    return 2 * x * scale
'''

INSTRUCTION = """# Add triple

## Required behaviour
1. `triple` returns three times its argument, scaled.
2. Negative numbers raise `ValueError` with the message `negative: {x}`.

## Constraints
- Existing behaviour is unchanged.
"""


def block(path, search, replace):
    return f"FILE: {path}\n<<<<<<< SEARCH\n{search}=======\n{replace}>>>>>>> REPLACE\n"


def solution(signature):
    return block("lib/m.py", "", f'\n\ndef triple({signature}):\n    """Three times x, scaled."""\n    if x < 0:\n'
                                 '        raise ValueError(f"negative: {x}")\n    return 3 * x * scale\n')


# `triple(4)` relies on a default for `scale` that the statement never mentions.
TESTS = '''```python
import pytest

from lib import m


def test_one():
    assert m.triple(4) == 12


def test_two():
    assert m.triple(5) == 15


def test_scale():
    assert m.triple(5, 2) == 30


def test_zero():
    assert m.triple(0, 7) == 0


def test_negative():
    with pytest.raises(ValueError, match="negative: -1"):
        m.triple(-1, 1)
```'''


class ScriptedLLM:
    """Answers by role. `solver` is what an engineer who only read the statement would write."""

    def __init__(self, repair):
        self.repair, self.calls, self.repair_prompts = repair, [], []

    def char_budget(self, role):
        return 60000

    def chat(self, role, system, user, *, salt="", meta=None, **kw):
        self.calls.append((role, salt))
        if meta is not None:
            meta["model"] = "scripted"
        if role == "spec":
            return INSTRUCTION
        if role == "tests":
            return TESTS
        if role == "repair":
            self.repair_prompts.append(user)
            return self.repair
        explicit = "`scale` defaults to 1" in user
        return solution("x, scale=1" if salt.startswith("impl") or explicit else "x, scale")

    def chat_json(self, role, system, user, **kw):
        return {"hidden_requirements": [], "realism": 5, "clarity": 5, "is_bug_fix": False}


@pytest.fixture
def cfg(tmp_path):
    up = tmp_path / "work" / "repo-upstream"
    (up / "lib").mkdir(parents=True)
    (up / "tests").mkdir()
    (up / "lib" / "__init__.py").write_text("")
    (up / "lib" / "m.py").write_text(LIB)
    (up / "tests" / "test_old.py").write_text("from lib import m\n\n\ndef test_double():\n    assert m.double(2, 1) == 4\n")
    git = ["git", "-c", "user.email=a@b", "-c", "user.name=t"]
    for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
        subprocess.run([*git, *cmd], cwd=up, check=True)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=up, capture_output=True, text=True, check=True).stdout.strip()
    raw = {
        "repo": {"name": "acme/lib", "url": "https://example.invalid/lib.git", "base_ref": "1.0", "base_commit": commit,
                 "license": "MIT", "language": "python", "description": "a library", "source_dir": "lib",
                 "import_root": ".", "tests_dir": "tests", "changelog": "C.md", "style_example": "tests/test_old.py"},
        "environment": {"python_image": "python:3.12", "pytest_version": "9"},
        "prompts": {"naming": "m.double", "api_example": "m.double(x)", "errors": "messages", "helpers": "none", "tests": "-"},
        "archetypes": [{"key": "maths", "title": "Maths", "files": ["lib/m.py"], "anchors": ["double"], "guidance": "g"}],
        "factory": {"oracle_repeats": 2, "fairness_rounds": 2}, "package": {"org": "acme", "author": "me"},
    }
    return Config(raw=raw, path=tmp_path, key="lib", workdir=tmp_path / "work")


IDEA = {"title": "Add triple", "slug": "triple", "files_to_modify": ["lib/m.py"], "rules": ["r"]}


def build(cfg, llm):
    # RepoMap normally reads the pinned base checkout; here the upstream clone is already at the base commit
    builder = Builder(cfg, llm, RepoMap(cfg.upstream_dir, "lib"), Path(sys.executable))
    return builder.build(archetypes_for(cfg)[0], dict(IDEA), "lib-triple")


def test_unfair_tests_are_found_and_the_statement_is_repaired(cfg, tmp_path):
    llm = ScriptedLLM(block("INSTRUCTION.md", "1. `triple` returns three times its argument, scaled.\n",
                            "1. `triple(x, scale=1)` returns three times `x`, scaled; `scale` defaults to 1.\n"))
    b = build(cfg, llm)
    first, second = b.fairness["attempts"]
    assert {n.split("::")[1] for n in first["failing"]} == {"test_one", "test_two"}
    assert second["failing"] == [] and b.fairness["solved"] is True
    assert "missing 1 required positional argument: 'scale'" in llm.repair_prompts[0]
    assert "`scale` defaults to 1" in b.instruction
    assert (len(b.f2p), b.p2p) == (5, ["tests/test_old.py::test_double"])
    assert b.mutation["score"] >= 0.6
    assert b.audit["deterministic"]["issues"] == []  # `negative: {x}` in the statement explains "negative: -1"

    pkg = write_package(cfg, b, tmp_path / "out")
    toml = (pkg / "task.toml").read_text()
    assert 'name = "acme/lib-triple"' in toml and "solved_from_statement = true" in toml
    assert json.loads((pkg / "tests" / "fail_to_pass.json").read_text()) == b.f2p


def test_unsolved_task_is_kept_but_labelled(cfg, tmp_path):
    # the "repair" changes nothing that matters, so the independent attempts keep failing
    llm = ScriptedLLM(block("INSTRUCTION.md", "", "- Take care.\n"))
    b = build(cfg, llm)
    assert b.fairness["solved"] is False and len(b.fairness["attempts"]) == 3
    assert "solved_from_statement = false" in (write_package(cfg, b, tmp_path / "out") / "task.toml").read_text()


def test_a_patch_that_breaks_existing_tests_is_rejected(cfg):
    class Breaking(ScriptedLLM):
        def chat(self, role, system, user, **kw):
            if role == "code":
                return solution("x, scale=1") + block("lib/m.py", "    return 2 * x * scale\n", "    return x\n")
            return super().chat(role, system, user, **kw)

    with pytest.raises(BuildFailed, match="BREAKS existing"):
        build(cfg, Breaking(block("INSTRUCTION.md", "", "- Take care.\n")))


def test_a_repair_that_changes_nothing_is_not_accepted(cfg):
    llm = ScriptedLLM(block("INSTRUCTION.md", "same\n", "same\n"))
    b = build(cfg, llm)
    assert len([c for c in llm.calls if c[0] == "repair"]) == 3  # asked again, then given up
    assert b.fairness["solved"] is False and "defaults to 1" not in b.instruction

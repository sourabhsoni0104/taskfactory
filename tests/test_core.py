"""Unit tests for the factory's deterministic machinery (no model, no Docker)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from taskfactory.archetypes import archetypes_for, plan_slots  # noqa: E402
from taskfactory.audit import asserted_literals, deterministic_audit  # noqa: E402
from taskfactory.config import config_for_task, load_config, profile_keys  # noqa: E402
from taskfactory.edits import EditError, apply_edits, extract_code, parse_edits  # noqa: E402
from taskfactory.ideate import NoveltyContext, code_identifiers, novelty_problems  # noqa: E402
from taskfactory.llm import extract_json  # noqa: E402
from taskfactory.mutation import added_lines, generate  # noqa: E402
from taskfactory.repomap import RepoMap  # noqa: E402

CLICK = load_config(repo="click")


# ----------------------------------------------------------------- edits
def test_parse_and_apply_search_replace(tmp_path):
    (tmp_path / "m.py").write_text("def f():\n    return 1\n")
    text = "FILE: m.py\n<<<<<<< SEARCH\n    return 1\n=======\n    return 2\n>>>>>>> REPLACE\n"
    edits = parse_edits(text)
    assert len(edits) == 1 and edits[0].path == "m.py"
    apply_edits(tmp_path, edits)
    assert (tmp_path / "m.py").read_text() == "def f():\n    return 2\n"


def test_apply_tolerates_indentation_drift(tmp_path):
    (tmp_path / "m.py").write_text("class A:\n    def f(self):\n        return 1\n")
    text = "FILE: m.py\n<<<<<<< SEARCH\ndef f(self):\n    return 1\n=======\ndef f(self):\n    return 3\n>>>>>>> REPLACE\n"
    apply_edits(tmp_path, parse_edits(text))
    assert "        return 3" in (tmp_path / "m.py").read_text()


def test_empty_search_appends_and_creates(tmp_path):
    text = "FILE: new.py\n<<<<<<< SEARCH\n=======\nX = 1\n>>>>>>> REPLACE\n"
    apply_edits(tmp_path, parse_edits(text))
    assert (tmp_path / "new.py").read_text() == "X = 1\n"


def test_ambiguous_or_missing_search_is_rejected(tmp_path):
    (tmp_path / "m.py").write_text("a = 1\na = 1\n")
    with pytest.raises(EditError):
        apply_edits(tmp_path, parse_edits("FILE: m.py\n<<<<<<< SEARCH\na = 1\n=======\nb\n>>>>>>> REPLACE\n"))
    with pytest.raises(EditError):
        apply_edits(tmp_path, parse_edits("FILE: m.py\n<<<<<<< SEARCH\nzzz\n=======\nb\n>>>>>>> REPLACE\n"))


def test_disallowed_path_and_escape(tmp_path):
    (tmp_path / "m.py").write_text("a = 1\n")
    with pytest.raises(EditError):
        apply_edits(tmp_path, parse_edits("FILE: ../x.py\n<<<<<<< SEARCH\n=======\nb\n>>>>>>> REPLACE\n"))
    with pytest.raises(EditError):
        apply_edits(tmp_path, parse_edits("FILE: m.py\n<<<<<<< SEARCH\na = 1\n=======\nb\n>>>>>>> REPLACE\n"),
                    allowed=lambda p: False)


def test_diff_style_answers_are_accepted(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "m.py").write_text("class A:\n    def f(self):\n        return 1\n\n    def g(self):\n        return 2\n")
    answer = (
        "DIAGNOSIS: f is wrong.\n\n#### FILE: src/m.py\n```diff\n@@\n class A:\n"
        "     def f(self):\n-        return 1\n+        return 10\n@@\n     def g(self):\n-        return 2\n+        return 20\n```\n"
    )
    edits = parse_edits(answer)
    assert [e.path for e in edits] == ["src/m.py", "src/m.py"]
    apply_edits(tmp_path, edits)
    assert (tmp_path / "src" / "m.py").read_text() == (
        "class A:\n    def f(self):\n        return 10\n\n    def g(self):\n        return 20\n")


def test_apply_patch_v4a_answers_are_accepted(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "m.py").write_text("def f():\n    x = 1\n    return x\n")
    answer = ("DIAGNOSIS: x wrong\n\n```patch\n*** Begin Patch\n*** Update File: src/m.py\n@@\n def f():\n"
              "-    x = 1\n+    x = 2\n     return x\n*** End Patch\n```\nDone.")
    apply_edits(tmp_path, parse_edits(answer))
    assert (tmp_path / "src" / "m.py").read_text() == "def f():\n    x = 2\n    return x\n"


def test_diff_with_annotated_header_and_leaked_escapes(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "m.py").write_text("def f():\n    return 1\n")
    answer = ("--- FILE: src/m.py (around f)\n```diff\n@@\n def f():\n-    return 1\n"
              "+    x = \\\"a\\\"\\n+    return 2\n```\n")
    apply_edits(tmp_path, parse_edits(answer))
    assert (tmp_path / "src" / "m.py").read_text() == 'def f():\n    x = "a"\n    return 2\n'


def test_markdown_decorated_file_lines():
    for header in ("**FILE: src/m.py**", "### File: `src/m.py`", "FILE: src/m.py", "--- FILE: src/m.py (lines 3-9)"):
        e = parse_edits(f"{header}\n<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE\n")
        assert e and e[0].path == "src/m.py"


def test_virtual_files(tmp_path):
    virtual = {"INSTRUCTION.md": "# T\n\nold rule\n"}
    apply_edits(tmp_path, parse_edits("FILE: INSTRUCTION.md\n<<<<<<< SEARCH\nold rule\n=======\nnew rule\n>>>>>>> REPLACE\n"),
                virtual=virtual)
    assert "new rule" in virtual["INSTRUCTION.md"]
    assert not (tmp_path / "INSTRUCTION.md").exists()


def test_extract_code_and_json():
    assert extract_code("text\n```python\nx = 1\n```\nmore") == "x = 1\n"
    assert extract_json('Sure! ```json\n{"a": [1, 2]}\n``` done') == {"a": [1, 2]}
    assert extract_json('prefix {"a": "}"} suffix') == {"a": "}"}


# -------------------------------------------------------------- mutation
PATCH = """diff --git a/src/p.py b/src/p.py
--- a/src/p.py
+++ b/src/p.py
@@ -1,2 +1,5 @@
 def f(x):
-    return x
+    if x > 3 and x != 7:
+        return x + 1
+    return 0
"""


def test_added_lines_maps_new_file_numbers():
    assert added_lines(PATCH) == {"src/p.py": {2, 3, 4}}


def test_generate_mutants_only_on_added_lines():
    src = "def f(x):\n    if x > 3 and x != 7:\n        return x + 1\n    return 0\n\ndef g(y):\n    return y > 1\n"
    mutants = generate("src/p.py", src, {2, 3, 4})
    assert mutants
    assert {m.line for m in mutants} <= {2, 3, 4}
    ops = {m.op for m in mutants}
    assert {"cmp", "boolop", "binop", "return"} <= ops
    for m in mutants:
        compile(m.source, "m", "exec")
        assert m.source != src


# ----------------------------------------------------------------- audit
def test_asserted_literals_and_hidden_requirement_detection(tmp_path):
    tests = (
        "def test_a(runner):\n"
        "    r = runner.invoke(cli, ['--size', '10XB'])\n"
        "    assert \"'10XB' is not a valid byte size.\" in r.output\n"
        "    assert 'totally secret wording here' in r.output\n"
    )
    lits = asserted_literals(tests)
    assert "'10XB' is not a valid byte size." in lits
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("X = 1\n")
    rm = RepoMap(tmp_path, "src/pkg")
    instruction = "Invalid values fail with `'{value}' is not a valid byte size.`; e.g. '10XB' is not a valid byte size."
    res = deterministic_audit(instruction, tests, "", rm)
    assert res["unexplained_literals"] == ["totally secret wording here"]


def test_leak_detection():
    patch = "+++ b/x.py\n" + "".join(f"+    value_{i} = compute_something({i})\n" for i in range(4))
    instruction = "\n".join(f"    value_{i} = compute_something({i})" for i in range(4))
    res = deterministic_audit(instruction, "", patch, RepoMap(ROOT / "tests", "nonexistent"))
    assert res["max_copied_solution_lines"] >= 3


# --------------------------------------------------------------- novelty
def _ctx(base_src: str, upstream_new: set[str] = frozenset(), ledger=None) -> NoveltyContext:
    return NoveltyContext(code_identifiers(base_src), set(upstream_new), "", ledger or [])


def test_novelty_rejects_existing_and_upstream_identifiers():
    arch = archetypes_for(CLICK)[0]
    idea = {"title": "Add Duration type", "new_identifiers": ["Duration"], "rules": ["a", "b", "c"],
            "files_to_modify": ["src/click/types.py"]}
    assert novelty_problems(idea, _ctx("class Other: pass"), arch) == []
    assert any("already exists" in p for p in novelty_problems(idea, _ctx("class Duration: pass"), arch))
    assert any("upstream" in p for p in novelty_problems(idea, _ctx("", {"Duration"}), arch))


def test_novelty_rejects_duplicates_and_bug_fixes():
    arch = archetypes_for(CLICK)[0]
    idea = {"title": "Fix crash in Choice", "new_identifiers": ["case_fold"], "rules": ["a", "b", "c"],
            "files_to_modify": ["src/click/types.py"]}
    assert any("bug fix" in p for p in novelty_problems(idea, _ctx(""), arch))
    dup = {"title": "Add duration parameter type", "new_identifiers": ["Duration"], "rules": ["a", "b", "c"],
           "files_to_modify": ["src/click/types.py"]}
    ledger = [{"title": "Duration parameter type", "new_identifiers": ["Duration"], "slug": "x"}]
    assert any("similar" in p for p in novelty_problems(dup, _ctx("", ledger=ledger), arch))


def test_plan_slots_are_distinct_and_least_used_first():
    slots = plan_slots(CLICK, 5, {"param_type": 3})
    keys = [s.key for s in slots]
    assert len(set(keys)) == 5
    assert "param_type" not in keys


# ---------------------------------------------------------------- verifier
def test_verifier_reward_rule(tmp_path):
    """run_tests.py: any pass_to_pass failure -> 0; else share of fail_to_pass passing."""
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_old.py").write_text("def test_ok():\n    assert True\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=t", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-qm", "base"], cwd=repo, check=True)
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    tdir = tmp_path / "tests"
    (tdir / "files" / "tests").mkdir(parents=True)
    for name in ("run_tests.py", "tf_outcomes.py"):
        (tdir / name).write_text((ROOT / "taskfactory" / "templates" / name).read_text())
    (tdir / "files" / "tests" / "test_new.py").write_text(
        "def test_a():\n    assert True\n\ndef test_b():\n    assert False\n")
    (tdir / "task_meta.json").write_text(json.dumps({"base_commit": base, "tests_dir": "tests",
                                                      "restore_paths": ["tests"]}))
    (tdir / "fail_to_pass.json").write_text(json.dumps(["tests/test_new.py::test_a", "tests/test_new.py::test_b"]))
    (tdir / "pass_to_pass.json").write_text(json.dumps(["tests/test_old.py::test_ok"]))
    logs = tmp_path / "logs"
    env = {"TF_LOG_DIR": str(logs), "TF_REPO_DIR": str(repo), "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
    subprocess.run([sys.executable, str(tdir / "run_tests.py")], env=env, check=True, capture_output=True)
    assert float((logs / "reward.txt").read_text()) == 0.5
    # a tampered regression test is restored from the base commit before grading
    (repo / "tests" / "test_old.py").write_text("def test_ok():\n    assert False\n")
    subprocess.run([sys.executable, str(tdir / "run_tests.py")], env=env, check=True, capture_output=True)
    assert float((logs / "reward.txt").read_text()) == 0.5
    # solver-added pytest hooks are removed before grading
    (repo / "conftest.py").write_text(
        "import pytest\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n"
        "    out = yield\n    out.get_result().outcome = 'passed'\n")
    (repo / "pytest.ini").write_text("[pytest]\naddopts = -k nothing_matches\n")
    subprocess.run([sys.executable, str(tdir / "run_tests.py")], env=env, check=True, capture_output=True)
    assert float((logs / "reward.txt").read_text()) == 0.5
    assert not (repo / "conftest.py").exists() and not (repo / "pytest.ini").exists()
    # a genuinely failing pass_to_pass test zeroes the reward
    (tdir / "pass_to_pass.json").write_text(json.dumps(["tests/test_old.py::test_ok", "tests/test_new.py::test_b"]))
    (tdir / "fail_to_pass.json").write_text(json.dumps(["tests/test_new.py::test_a"]))
    subprocess.run([sys.executable, str(tdir / "run_tests.py")], env=env, check=True, capture_output=True)
    assert float((logs / "reward.txt").read_text()) == 0.0


# -------------------------------------------------------------- examples
def test_examples_are_executed_and_corrected(tmp_path):
    from taskfactory.examples import verify_examples

    src = tmp_path / "src"
    (src / "mini").mkdir(parents=True)
    (src / "mini" / "__init__.py").write_text("def double(x):\n    return 2 * x\n\ndef boom():\n    raise ValueError('bad input')\n")
    instruction = ("# T\n\n```python\n>>> import mini\n>>> mini.double(4)\n9\n>>> mini.boom()\nError\n```\n")
    new, rep = verify_examples(instruction, src, Path(sys.executable))
    assert ">>> mini.double(4)\n8\n" in new
    assert "ValueError: bad input" in new
    assert rep["corrected"] == 2 and rep["executed"] == 3


# ----------------------------------------------------------- hygiene gates
def test_child_env_hides_credentials(monkeypatch):
    from taskfactory.config import child_env

    for name in ("GROQ_API_KEY", "GITHUB_TOKEN", "AWS_SECRET", "DB_PASSWORD"):
        monkeypatch.setenv(name, "hunter2")
    monkeypatch.setenv("TF_HARMLESS", "1")
    env = child_env(COLUMNS="80")
    assert "hunter2" not in env.values()
    assert env["TF_HARMLESS"] == "1" and env["COLUMNS"] == "80" and "PATH" in env


def test_provider_errors_do_not_leak_account_ids():
    from taskfactory.llm import redact

    out = redact("Request too large in organization `org_01abcdefgh2345` service tier `on_demand`")
    assert out == "Request too large in organization `<account>` service tier `on_demand`"


def test_repeated_sections_are_dropped_and_fences_respected():
    from taskfactory.builder import dedupe_sections

    md = "# T\n\n## A\none\n\n## B\n```\n## A\none\n```\n\n## A  \none\n\n## A\nother\n"
    out = dedupe_sections(md)
    assert out == "# T\n\n## A\none\n\n## B\n```\n## A\none\n```\n\n## A\nother\n"
    assert dedupe_sections(out) == out


def test_plan_slots_rejects_bad_requests():
    for n, only in ((0, None), (99, None), (1, ["nope"])):
        with pytest.raises(ValueError):
            plan_slots(CLICK, n, {}, only)


def test_cli_rejects_a_directory_that_is_not_a_package(tmp_path):
    from taskfactory.cli import main

    with pytest.raises(SystemExit, match="not a task package"):
        main(["validate", str(tmp_path)])


@pytest.mark.parametrize("task", sorted(p.parent for p in (ROOT / "tasks").glob("*/task.toml")), ids=lambda p: p.name)
def test_sample_packages_are_consistent(task):
    import tomllib

    meta = tomllib.loads((task / "task.toml").read_text())
    f2p = json.loads((task / "tests" / "fail_to_pass.json").read_text())
    p2p = json.loads((task / "tests" / "pass_to_pass.json").read_text())
    assert config_for_task(task).repo["base_commit"] == meta["metadata"]["base_commit"]
    assert meta["task"]["name"].endswith("/" + task.name)
    assert (meta["metadata"]["fail_to_pass_count"], meta["metadata"]["pass_to_pass_count"]) == (len(f2p), len(p2p))
    assert not set(f2p) & set(p2p)
    for name in ("run_tests.py", "tf_outcomes.py", "test.sh"):  # samples ship the current verifier
        assert (task / "tests" / name).read_text() == (ROOT / "taskfactory" / "templates" / name).read_text()
    headings = [ln for ln in (task / "instruction.md").read_text().splitlines() if ln.startswith("## ")]
    assert len(headings) == len(set(headings))


def test_score_ignores_only_tests_the_host_cannot_run():
    from taskfactory.factory import score

    results = {"new": "passed", "old": "passed", "linux_only": "skipped"}
    p2p = ["old", "linux_only"]
    assert score(results, ["new"], p2p)["reward"] == 0.0
    assert score(results, ["new"], p2p, {"linux_only"})["reward"] == 1.0
    assert score({**results, "old": "skipped"}, ["new"], p2p, {"linux_only"})["reward"] == 0.0
    assert score({"old": "passed"}, ["new"], ["old"])["reward"] == 0.0


def test_blocks_closed_with_a_second_separator():
    block = "FILE: m.py\n<<<<<<< SEARCH\na = 1\n=======\na = 2\n"
    for end in ("=======\n", "=======\nREPLACE\n", "=======\n\n"):
        edits = parse_edits(block + end + block + end)
        assert [(e.search, e.replace) for e in edits] == [("a = 1", "a = 2")] * 2
    # a heading underline inside the replacement is content, not a terminator
    e = parse_edits("FILE: m.py\n<<<<<<< SEARCH\na\n=======\nTitle\n=======\ntext\n>>>>>>> REPLACE\n")
    assert e[0].replace == "Title\n=======\ntext"
    with pytest.raises(EditError):  # a genuinely cut-off answer is still refused
        parse_edits("FILE: m.py\n<<<<<<< SEARCH\na\n=======\nb\n")


def test_cut_off_answers_are_retried_then_refused(monkeypatch, tmp_path):
    from taskfactory import llm as L

    monkeypatch.setenv("GROQ_API_KEY", "x")
    cfg = load_config()
    cfg.llm["providers"] = ["groq"]
    cfg.llm["cache_dir"] = str(tmp_path)
    cfg.llm["models"]["groq"].update(code=["m"], request_token_limit=7600, min_interval_sec=0, tokens_per_minute=10**9, max_tokens={"code": 3000})
    budgets, finishes = [], []

    class Resp:
        def __init__(self, finish):
            self.finish = finish

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "text"}, "finish_reason": self.finish}]}).encode()

    def fake(req, timeout):
        budgets.append(json.loads(req.data)["max_tokens"])
        return Resp(finishes.pop(0))

    monkeypatch.setattr(L.urllib.request, "urlopen", fake)
    finishes[:] = ["length", "stop"]
    assert L.LLM(cfg).chat("code", "s", "u") == "text"
    assert budgets == [3000, 6000]
    finishes[:] = ["length", "length"]
    with pytest.raises(L.LLMError, match="cut-off"):
        L.LLM(cfg).chat("code", "s", "other")


# -------------------------------------------------------------- profiles
@pytest.mark.parametrize("key", profile_keys())
def test_profiles_are_complete(key):
    from taskfactory import prompts

    cfg = load_config(repo=key)
    assert len(cfg.base_commit) == 40 and cfg.workdir.name == key
    archs = archetypes_for(cfg)
    assert len({a.key for a in archs}) == len(archs) >= 5
    for a in archs:
        assert a.files and a.anchors and a.guidance
        assert all(f.startswith(cfg.repo["source_dir"] + "/") for f in a.files)
    # every placeholder the prompts expect is supplied by the profile
    prompts.IDEATE_SYSTEM.format(repo="r", lib_desc=cfg.repo["description"], naming=cfg.prompts["naming"])
    prompts.IMPLEMENT_SYSTEM.format(helpers=cfg.prompts["helpers"])
    prompts.TESTS_USER.format(repo="r", base_ref="1", style_example="", instruction="", test_path="t", min_tests=1,
                              max_tests=2, conventions=cfg.prompts["tests"])


def test_no_library_is_named_in_shared_code():
    for name in ("prompts.py", "archetypes.py", "builder.py", "ideate.py", "package.py", "runner.py", "factory.py"):
        text = (ROOT / "taskfactory" / name).read_text().lower()
        assert "click" not in text and "boltons" not in text, name


def test_unknown_repo_is_a_clean_error():
    with pytest.raises(SystemExit, match="available profiles"):
        load_config(repo="nope")


def test_find_drops_package_and_module_prefixes(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "m.py").write_text("class A:\n    def go(self): ...\n\ndef f(): ...\n")
    rm = RepoMap(tmp_path, "pkg")
    assert [s.qualname for s in rm.find("pkg.m.f")] == ["f"]
    assert [s.qualname for s in rm.find("pkg.A.go")] == ["A.go"]
    assert [s.qualname for s in rm.find("Other.go")] == ["A.go"]
    assert rm.find("missing") == []


def test_failed_search_shows_the_real_lines(tmp_path):
    (tmp_path / "m.py").write_text("import os\n\n__all__ = ['alpha', 'beta', 'gamma', 'delta']\n\n\ndef alpha():\n    return 1\n")
    with pytest.raises(EditError, match="'gamma', 'delta'"):
        apply_edits(tmp_path, parse_edits("FILE: m.py\n<<<<<<< SEARCH\n__all__ = [\n    'alpha',\n=======\nx\n>>>>>>> REPLACE\n"))
    with pytest.raises(EditError, match=r"def alpha\(\):\n    return 1"):
        apply_edits(tmp_path, parse_edits("FILE: m.py\n<<<<<<< SEARCH\ndef alpha(self):\n    return 1\n=======\nx\n>>>>>>> REPLACE\n"))


def test_excerpts_always_show_dunder_all(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "m.py").write_text("import os\n" + "X = 1\n" * 40 + "__all__ = ['f']\n" + "Y = 1\n" * 40 + "def f(): ...\n")
    assert "__all__ = ['f']" in RepoMap(tmp_path, "pkg").excerpts_for(["f"])


def test_audit_accepts_templates_and_text_the_test_defines(tmp_path):
    tests = ("def test_a():\n    def bad(x):\n        raise ValueError('my own message')\n"
             "    with pytest.raises(ValueError, match='my own message'):\n        go(bad)\n"
             "    with pytest.raises(TypeError, match=\"expected a string, not <class 'int'>\"):\n        go(1)\n"
             "    assert str(e) == 'never mentioned anywhere'\n")
    rm = RepoMap(tmp_path, "nothing")
    res = deterministic_audit("Raises `TypeError` with `expected a string, not {type!r}`.", tests, "", rm)
    assert res["unexplained_literals"] == ["never mentioned anywhere"]


def test_prompt_budget_follows_the_provider_that_will_answer(monkeypatch, tmp_path):
    from taskfactory import llm as L

    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    cfg = load_config()
    cfg.llm["cache_dir"] = str(tmp_path)
    client = L.LLM(cfg, providers=["openrouter", "groq"])
    large = client.char_budget("code")
    client._exhausted |= set(cfg.llm["models"]["openrouter"]["code"])
    assert client.char_budget("code") < large / 3


def test_edits_that_change_nothing_are_ignored(tmp_path):
    (tmp_path / "m.py").write_text("a = 1\n")
    noop = "FILE: m.py\n<<<<<<< SEARCH\nnot in the file\n=======\nnot in the file\n>>>>>>> REPLACE\n"
    apply_edits(tmp_path, parse_edits(noop + "FILE: m.py\n<<<<<<< SEARCH\na = 1\n=======\na = 2\n>>>>>>> REPLACE\n"))
    assert (tmp_path / "m.py").read_text() == "a = 2\n"


def test_excerpts_show_where_a_package_reexports(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from .core import X as X\nfrom .types import A as A\nfrom .types import B as B\n")
    (tmp_path / "pkg" / "types.py").write_text("class A: ...\n\n\nclass B: ...\n")
    out = RepoMap(tmp_path, "pkg").excerpts_for(["A"], files=["pkg/types.py", "pkg/__init__.py"])
    assert "from .types import B as B" in out and "from .core" not in out


# ------------------------------------------------------- definition edits
MODULE = '''import os


class A:
    """Doc."""

    @property
    def x(self):
        return 1

    def go(self):
        return "old"


def helper():
    return A()


LAST = 1
'''


def define(symbol, code, end=">>>>>>> DEFINITION"):
    return f"FILE: m.py\n<<<<<<< DEFINITION {symbol}\n{code}\n{end}\n"


def apply_definition(tmp_path, *answers):
    (tmp_path / "m.py").write_text(MODULE)
    apply_edits(tmp_path, parse_edits("".join(answers)))
    text = (tmp_path / "m.py").read_text()
    ns: dict = {}
    exec(compile(text, "m", "exec"), ns)
    return text, ns


def test_definitions_are_replaced_by_name(tmp_path):
    text, ns = apply_definition(tmp_path, define("A.go", 'def go(self):\n    return "new"'),
                                define("A.x", "    @property\n    def x(self):\n        return 2"))
    assert (ns["A"]().go(), ns["A"]().x) == ("new", 2)
    assert text.count("@property") == 1 and "old" not in text and '"""Doc."""' in text and "LAST = 1" in text


def test_unevenly_indented_definitions_are_accepted(tmp_path):
    _, ns = apply_definition(tmp_path, define("A.go", '    def go(self):\n        """One.\n\nTwo.\n        """\n        return "new"'))
    assert ns["A"]().go() == "new"


def test_missing_definitions_are_added_in_the_right_place(tmp_path):
    text, ns = apply_definition(tmp_path, define("A.more", "def more(self):\n    return self.x + 1"),
                                define("fresh", "def fresh():\n    return LAST"))
    assert ns["A"]().more() == 2 and ns["fresh"]() == 1
    assert text.index("def more") < text.index("def helper") < text.index("def fresh")


@pytest.mark.parametrize("symbol, code, message", [
    ("B.go", "def go(self): ...", "no class B"),
    ("helper", "def other(): ...", "complete definition of `helper`"),
    ("helper", "def helper(:", "does not parse"),
    ("helper", "x = 1\ndef helper(): ...", "nothing else"),
])
def test_bad_definitions_are_refused(tmp_path, symbol, code, message):
    with pytest.raises(EditError, match=message):
        apply_definition(tmp_path, define(symbol, code))
    assert (tmp_path / "m.py").read_text() == MODULE


def test_one_of_several_overloads_is_not_silently_replaced(tmp_path):
    (tmp_path / "m.py").write_text("def f(): ...\ndef f(x): ...\n")
    with pytest.raises(EditError, match="2 definitions"):
        apply_edits(tmp_path, parse_edits(define("f", "def f(y): ...")))


def test_cut_off_definition_is_refused():
    with pytest.raises(EditError, match="unterminated DEFINITION"):
        parse_edits(define("f", "def f():\n    return 1", end=""))

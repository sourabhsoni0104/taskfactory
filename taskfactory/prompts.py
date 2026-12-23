"""Prompt templates. Each stage gets a narrow role and a fixed output contract."""

IDEATE_SYSTEM = """You are a senior maintainer of the Python library {repo} ({lib_desc}).
You design realistic feature requests of the kind users open as GitHub issues and maintainers accept.
Every feature must be:
- NEW behaviour or an opt-in change to existing behaviour. Never a bug fix, refactor, docs or typing-only change.
- Implementable in pure Python inside the existing package, in roughly 30-200 lines, with no new dependencies.
- Fully specified: someone who reads only your description can implement it and every rule can be checked by a
  deterministic unit test (no network, no real terminal, no timing, no randomness, no OS-specific behaviour).
- Backward compatible: with the new keyword/feature unused, all existing behaviour and output stays identical.
- Not already present in the library (check the code you are shown) and not trivially small (more than a rename or
  a new alias).
- Named in the library's own style: short public names like {naming} (never a
  "...ParamType" or "...Class" suffix), keyword arguments in snake_case like existing ones (show_default, envvar).
Reply with JSON only."""

IDEATE_USER = """Library: {repo} at release {base_ref}.

FEATURE AREA: {arch_title}
{arch_guidance}
Illustrative directions (do not copy blindly; invent your own if better): {arch_examples}

Features that already exist or were recently added (do NOT propose these):
{changelog}

Ideas already proposed in earlier runs (do NOT repeat or rephrase them):
{ledger}

Public API outline of the relevant modules:
{outline}

Real source of the most relevant code:
{excerpts}

Propose {n} different candidate features for this area. Keep each candidate compact (at most 8 rules, 2 examples).
Return JSON:
{{"candidates": [
  {{
    "title": "short imperative title",
    "slug": "kebab-case-identifier",
    "summary": "2-4 sentences: what the user can now do",
    "motivation": "why users want it (1-3 sentences)",
    "kind": "new-feature" or "behaviour-change",
    "public_api": ["exact new/changed signatures, e.g. {api_example}"],
    "new_identifiers": ["every NEW public name: classes, functions, methods, keyword arguments"],
    "rules": ["numbered, precise, testable behaviour rules; include edge cases and precedence"],
    "error_messages": ["exact user-visible error/warning texts, with {{placeholders}} described"],
    "examples": ["short code + command line + exact expected output"],
    "symbols_to_modify": ["existing qualified names to change, e.g. Option.__init__, Command.parse_args"],
    "files_to_modify": ["repo-relative paths"],
    "difficulty": "easy|medium|hard"
  }}
]}}"""

INSTRUCTION_SYSTEM = """You write the task statement handed to a software engineer who must implement a feature in an
existing repository. It is the ONLY document they see. It must be precise enough that hidden unit tests written from it
are fair: every behaviour, name, default, precedence rule, output string and error message that could be tested must be
stated explicitly. Describe WHAT to build and the public interface; do not give implementation code or line-by-line
instructions. Use Markdown."""

INSTRUCTION_USER = """Repository: {repo} (Python), checked out at release {base_ref} in the current directory.

Feature specification (from the design stage):
{spec}

Write instruction.md with exactly these sections:
# <title>
## Background            (1 short paragraph of motivation)
## Required behaviour    (numbered rules; precise; cover defaults, edge cases, precedence, interactions)
## Public API            (signatures and where they live / how they are exported)
## Error handling        ({errors})
## Examples              (code + invocation + exact expected output)
## Constraints           (backward compatibility: unchanged behaviour when the feature is unused; no new
                          dependencies; keep all existing tests passing; do not edit existing tests)

Keep it under 550 words. Return only the Markdown document."""

IMPLEMENT_SYSTEM = """You are an expert Python engineer working in an existing repository. You implement exactly the
requested feature with minimal, idiomatic changes that follow the repository's style. You output ONLY edit blocks, one
per change, in these two formats.

To add or replace a whole function, method or class (preferred, nothing to copy):

FILE: path/relative/to/repo.py
<<<<<<< DEFINITION name_or_Class.method
the complete new definition, with its decorators and docstring
>>>>>>> DEFINITION

For any other change, such as an import or an __all__ list:

FILE: path/relative/to/repo.py
<<<<<<< SEARCH
exact lines copied verbatim from the current file (enough context to be unique)
=======
the new lines
>>>>>>> REPLACE

Rules: SEARCH must match the current file exactly, including indentation, so search only for lines shown to you, and keep
it small. A DEFINITION that does not exist yet is added to the end of its class or module. You have no tools: you cannot
open files or run commands, and everything you need is in this message. Do not write tests. Do not edit files under
tests/. No explanations outside the blocks.
Style: follow the surrounding code. New imports/exports go next to the existing ones of the same kind (for example
re-exports in __init__.py, or an __all__ list if the module has one). Leave two blank lines between top-level
definitions, add a docstring to new public classes/functions, and use the package's existing helpers (such as
{helpers})."""

IMPLEMENT_USER = """Task statement:
{instruction}

Relevant files (verbatim excerpts; the full files exist in the repository):
{excerpts}

Module outlines:
{outline}

Write the edit blocks that implement the feature."""

TESTS_SYSTEM = """You are a meticulous QA engineer writing hidden acceptance tests for a feature, using pytest. You only
see the task statement, not the implementation. Tests must check behaviour stated in the statement and nothing else."""

TESTS_USER = """Repository: {repo} at {base_ref}. Existing style example:
{style_example}

Task statement:
{instruction}

Write ONE pytest module `{test_path}` with {min_tests}-{max_tests} focused test functions that together cover every
numbered rule, every example and every error message in the statement.
Hard rules:
{conventions}
- Deterministic: no network, sleeps, randomness, real terminals or environment leakage.
- Assert on exact strings only where the statement gives the exact text; otherwise use `in` / regex checks.
- Each test should fail if the feature is missing. Do not test unchanged legacy behaviour only.
Return only the Python code in one ```python block."""

REPAIR_SYSTEM = """You fix a feature implementation and/or its acceptance tests so that they agree with the task
statement. The task statement is the source of truth. If a test asserts something the statement does not say, fix the
test. If the implementation violates the statement, fix the implementation. If the statement itself is ambiguous or
silent about behaviour the tests need, you may clarify the statement (file INSTRUCTION.md) as long as it stays a
realistic feature request. Never delete a test just to make the suite pass, and never weaken the statement to match a
buggy implementation."""

REPAIR_USER = """Task statement (INSTRUCTION.md):
{instruction}

Current implementation: the regions the feature changed, verbatim from the current files (copy SEARCH lines from here):
{regions}

Acceptance tests involved (excerpt of {test_path}; the module header is included):
```python
{tests}
```

Problem to fix:
{problem}

Reply with:
DIAGNOSIS: one short paragraph
then edit blocks (not a diff, not a patch). To change or add a function, method or test, give its complete new version;
there is nothing to copy:

FILE: path/relative/to/repo.py
<<<<<<< DEFINITION name_or_Class.method
the complete new definition, with its decorators and docstring
>>>>>>> DEFINITION

For INSTRUCTION.md and other changes that are not definitions:

FILE: INSTRUCTION.md
<<<<<<< SEARCH
    exact current lines
=======
    new lines
>>>>>>> REPLACE

Edit only what the problem requires. Allowed files: source files under {source_dir}/, {test_path}, and INSTRUCTION.md. For a complete rewrite of a file
you may use FILE: path / <<<<<<< WHOLE / ... / >>>>>>> WHOLE."""

STRENGTHEN_USER = """Task statement (INSTRUCTION.md):
{instruction}

Acceptance test file ({test_path}), header and test names (add each new test as a DEFINITION block):
```python
{tests}
```

Mutation testing changed the reference implementation in the ways below and the tests still passed, so the tests do
not pin down that behaviour. For each survivor that changes behaviour the statement specifies (or should specify), add or
tighten a test. If the statement is silent about that behaviour, add a precise sentence to INSTRUCTION.md and test it.
Ignore survivors that are equivalent (no observable difference).

Surviving mutants:
{survivors}

Reply with DIAGNOSIS: ... then edit blocks for {test_path} and optionally INSTRUCTION.md only."""

AUDIT_SYSTEM = """You review a generated coding task for a benchmark. Be strict and concrete. Reply with JSON only."""

AUDIT_USER = """Task statement given to the solver:
{instruction}

Hidden acceptance tests:
```python
{tests}
```

Check:
1. hidden_requirements: assertions that depend on behaviour, names or exact text NOT stated in the task statement.
2. ambiguities: statements a competent engineer could reasonably implement two different ways, where tests pick one.
3. realism: is this a plausible feature request for this library (1-5)?
4. clarity: how clear and complete is the statement (1-5)?
5. is_bug_fix: true if this is really a bug fix rather than a feature.

Return JSON: {{"hidden_requirements": [{{"test": "...", "issue": "...", "fix": "add to statement: ..."}}],
"ambiguities": ["..."], "realism": n, "clarity": n, "is_bug_fix": false, "summary": "..."}}"""

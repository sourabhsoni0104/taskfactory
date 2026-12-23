# Design notes

How `taskfactory` works and why. For installation and commands see the [README](../README.md).

## 1. What the factory does

`taskfactory` reads a local clone of a library pinned at a release and produces Harbor 0.25 task packages that each ask a
coding agent to implement a **new feature** (or an opt-in change to existing behaviour). It is a loop,
not a one-off script: every run plans N slots, fills each slot with an idea that survives all gates,
and records every accepted and rejected idea in a ledger so later runs do not repeat them.

Slots are independent, so `run -w N` builds N of them in parallel threads. Each slot works in its own
git worktree; the ledger, task ids, worktree creation and the rate limiter are guarded by locks, and
every slot starts from the same ledger snapshot, so prompts (and therefore the answer cache) do not
depend on thread timing.

The central design decision: **models propose, deterministic code decides.** Free-tier models
write ideas, specs, patches and tests; whether a task ships is decided only by executed checks.
That is what makes small free models usable.

## 2. Repositories and base commits

Everything specific to a library lives in a profile, `repos/<name>.toml`; the shared code names none (a unit test
enforces this). There are two: click 8.5.1, described below, and boltons 26.2.0 (`4332b35a278d`, 519 tests in
about 2 s), whose independent modules keep prompts small enough for the tightest free tiers.

| | |
|---|---|
| Repository | https://github.com/pallets/click (BSD-3-Clause) |
| Base commit | `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`, tag `8.5.1`, released 2026-11-09 |
| Base suite (macOS venv) | 2433 passed, 25 skipped, 1 xfailed (31 000 stress tests deselected by click's own config) |
| Base suite (Linux task image) | 2434 passed, 24 skipped, 1 xfailed |

Why click: Python and pytest give fast, deterministic feedback (the full suite runs in about 6 s),
so the factory can afford many validation runs per task (base, oracle ×3, 40 mutants, Docker ×3).
Its public API (parameter types, options, groups, help rendering, testing utilities) offers many
independent behavioural axes, which is what the variation strategy needs.

`setup` verifies that the tag points at the configured commit and that the suite is green before
anything is generated (`evidence/base_suite/`). The task image also re-runs the suite at build
time, so a package can never be built on a red base.

## 3. Pipeline stages

| # | Stage | Model? | Gate / output |
|---|---|---|---|
| 1 | Setup: clone, pin, venv, base suite | no | base suite must pass |
| 2 | Plan slots: N distinct archetypes, least-used first | no | one archetype per task |
| 3 | Ideate: 2 candidates per call from the archetype's real source | yes | novelty gate (section 4) |
| 4 | Specify: `instruction.md` with numbered rules, API, errors, examples | yes | |
| 5 | Implement: reference patch as SEARCH/REPLACE edits, applied and compiled | yes | edits must apply and compile |
| 6 | Hidden tests: written from `instruction.md` only (black box) | yes | ≥4 tests, valid Python |
| 7 | Converge: base run + oracle run + full regression suite | no | see below; failures go to a repair model (≤5 rounds) |
| 8 | Mutation testing of the reference patch | no | score ≥ 0.6, else test strengthening (≤2 rounds) |
| 9 | Execute the instruction's examples on the oracle | no | claimed output replaced by real output |
| 10 | Audit: asserted literals vs statement, solution leakage, model review | partly | unstated requirements are written into the statement (1 round) |
| 11 | Fairness: a fresh solution from the statement alone faces the hidden tests | yes | failures make the statement explicit or relax the test (≤2 rounds) |
| 12 | Final classification in the Linux task image, oracle repeated | no | F2P ≥ 4, no flaky tests, simulated nop 0.0 and oracle 1.0 |
| 13 | Package + Harbor matrix (`harbor run -a nop` / `-a oracle`) | no | nop reward 0.0, oracle reward 1.0 |

Converge gate (stage 7):
* every hidden test passes with the reference patch;
* every existing repository test still passes (features must be backward compatible);
* at least 4 hidden tests **fail** on the untouched repository;
* hidden tests that already pass on the base are kept only as regression guards (pass_to_pass).

The repair prompt gets the statement, the changed source regions verbatim, the failing tests and the
pytest output, and may edit the source, the tests or the statement. The statement is the source of
truth: tests that assert unstated behaviour are fixed, implementations that violate it are fixed,
and ambiguous rules are clarified in the statement.

## 4. Variation strategy

Variation is designed in, not hoped for:

1. **Archetypes** (in the profile) are behavioural axes of the library. For click there are eight, each with its
   owning modules and anchor symbols: new parameter types, cross-parameter constraints, help
   rendering, sub-command dispatch, testing utilities, terminal UI, value sources (env vars and
   defaults) and shell completion. A run of five tasks draws five different archetypes, so tasks
   differ in which part of the library changes and in the kind of rule added (conversion,
   validation, rendering, dispatch, tooling), not in wording.
2. **Grounding**: ideation sees the real outline and source of the archetype's modules plus the
   upstream changelog, so ideas fit the code and avoid existing features.
3. **Novelty gate** (deterministic): every new public identifier the idea declares is checked
   against all identifiers in the base source (AST) and against identifiers that only exist on
   upstream `main` (so features click added after 8.5.1 are rejected). Ideas outside the
   archetype's files, with fewer than 3 rules, or titled like a bug fix are rejected.
4. **Similarity gate**: token Jaccard ≥ 0.5 between an idea's title and identifiers and any earlier
   idea in the ledger rejects it, across runs.
5. **Measured**: `evidence/REPORT.md` reports the pairwise Jaccard overlap of files and symbols
   touched by the reference patches.

## 5. Validation design

**Lists.** `tests/fail_to_pass.json` holds the hidden tests that fail at base and pass with the
reference patch, in both the local run and the Linux task image. `tests/pass_to_pass.json` holds
every test that passes at base and with the patch in the Linux task image: the repository's whole
existing suite plus any hidden test that already passed at base. They are computed in the grading
image because platforms differ (one click test is skipped on macOS but runs on Linux).

**Reward** (`tests/run_tests.py`): any pass_to_pass test not passing → 0.0; otherwise the share of
fail_to_pass tests passing. Tests missing from the run (collection errors) count as failures;
pytest runs with `--continue-on-collection-errors` so a broken feature module cannot hide
regression results.

**Tamper resistance.** Packages use Harbor's **separate verifier**: a `[[verifier.collect]]` hook
snapshots the agent's repository as `git diff --binary <base_commit>` into `/logs/artifacts`, and the
verifier, a fresh container built from the same Dockerfile, applies only that patch. The verifier
also restores `tests/` and `pyproject.toml` from the base commit and removes untracked files under
`tests/` before installing the hidden tests. An agent therefore cannot weaken the regression suite,
edit site-packages, or uninstall pytest to influence its grade. The packages pass `harbor lint`
with its default rules, which include the separate-verifier rule.

**Fairness.** The solution and the tests go through the same repair loop, so they can converge on a rule that the
statement never states, and every other gate still passes. Stage 11 has a model implement the feature from
`instruction.md` and base source only. The tests it fails go to the repair model, which must either state the
missing rule or relax the test, and may not touch the implementation. If tests change, mutation testing runs again.
A task that stays unsolved is kept, since it may simply be hard, and is marked `solved_from_statement = false`.
`taskfactory solve` runs the same check on finished packages, preferably with a model other than the author.

**Docker classification** runs with `--network none`, which demonstrates that no test needs
network access.

**Mutation testing** (`taskfactory/mutation.py`) mutates only lines the reference patch adds, using
AST operators (comparison swaps, `and`/`or`, dropped `not`, arithmetic swaps, constant changes,
negated `if`, `return None`, statement deletion). Up to 40 mutants per task are sampled across
operator kinds. A mutant is killed when any fail_to_pass test stops passing. The unparsed
(unmutated) file is run first, so formatting changes cannot count as kills. Below a 0.6 score the
surviving mutants go to a strengthening prompt, which adds tests and, if the statement is silent,
a precise rule.

**Examples are executed.** Click-command examples in `instruction.md` are run with `CliRunner`
against the reference solution, and the real output replaces whatever the model claimed. The
first probe run showed why: the model wrote `Error: Invalid duration format.`, while click prints
`Usage: …` and `Error: Invalid value for '--timeout': Invalid duration format.`

**Hidden-requirement audit.** Every string literal used in an assertion must appear in the statement
(filled-in message templates count), in the base source, or be defined by the test itself; otherwise the statement is amended. A model review also scores realism and
clarity, lists hidden requirements and flags bug fixes (a bug fix rejects the task).

## 6. Models and tools

| Role | Groq models (fallback order) | Why |
|---|---|---|
| ideate | qwen3.8-27b → gpt-oss-120b → gpt-oss-20b | grounded, structured JSON |
| spec | gpt-oss-20b → qwen3.8-27b → gpt-oss-120b | precise technical writing |
| code, repair | gpt-oss-120b (medium reasoning) → qwen3.8-27b → gpt-oss-20b | strongest coder available |
| tests | qwen3.8-27b → gpt-oss-120b → gpt-oss-20b | a different model from the implementer, for independent tests |
| audit | gpt-oss-20b → qwen3.8-27b | cheap reviewer |

OpenRouter's free models (`nvidia/nemotron-3-ultra-550b-a55b:free`, fallback `nemotron-3.5-super-vl:free`)
are configured as the primary provider, with Groq as fallback; Mistral is supported the same way but now needs a paid
plan. The click samples were generated with the Groq models above and the boltons sample with Nemotron. NVIDIA NIM was evaluated and dropped: on its free endpoint Kimi K3.1 Pro
needed about 380 s per answer and Mistral Large 4 often returned empty content.

Free-tier engineering: Groq's free tier allows 8 000 tokens per minute per model, counting prompt
plus completion. The client keeps a rolling 60-second token window per model, sizes every prompt
to the primary provider's per-request budget (`char_budget`), skips a model whose daily quota is
exhausted, sizes prompts again when a provider's quota runs out, and caches every answer
on disk keyed by model and prompt. Interrupted runs therefore resume for free, and a rerun is
reproducible.

Edits name a definition and give its complete new version, or use SEARCH/REPLACE. Models also answer in other
dialects, which are accepted too: whole-file
blocks, unified-diff hunks and the `*** Begin Patch` format that gpt-oss prefers.

Other tools: Harbor 0.25 (task format, lint, nop/oracle runs), Docker with Colima on macOS,
git (worktrees per task, patches), pytest 9.2 (click's runner).

## 7. Reused components

* Harbor's task layout, oracle and nop agents, separate-verifier mode and lint rules.
* SWE-bench conventions: fail_to_pass / pass_to_pass lists and the test-file restore before grading.
* click's own test suite, `conftest.py` and `runner` fixture; hidden tests follow its style.
* The SEARCH/REPLACE edit format popularised by open-source coding agents, and OpenAI's V4A patch
  format, which gpt-oss models emit natively.

## 8. Assumptions and limitations

* Features must be backward compatible: existing tests may not change. Tasks that intentionally
  change existing tested behaviour are out of scope for this version.
* Task difficulty is moderate by construction (one feature, usually 1-2 files, 30-200 lines);
  the archetypes favour behaviour that can be tested through `CliRunner` without a real terminal.
* A test that passes at base is never counted as fail_to_pass, so an agent cannot earn reward for
  behaviour the repository already had.
* Mutation testing measures test strength only on lines the reference patch adds; behaviour
  implemented by deleting code is covered by the converge gate, not by mutants.
* Model review scores (realism, clarity) are advisory; acceptance depends on executed gates.

## 9. Failure cases and fixes found while building

Everything below was fixed in the factory's code. One package was also corrected by hand: the statement of
`click-byte-size`, generated before the fairness check existed, gained the two rules that check found missing.

| Observation | Fix in the factory |
|---|---|
| click's pager tests failed in `python:3.12-slim` (no `less`) | image installs `less`; build fails if the base suite is red |
| one test is skipped on macOS but runs on Linux | final lists are computed inside the Linux task image |
| pytest aborts the whole run on one collection error | `--continue-on-collection-errors` in the factory and the verifier |
| Colima shares only `$HOME`, so bind mounts from `/var/folders` were empty | factory temp dirs live under `work/` |
| Groq free tier: 8 000 tokens per minute per model | token-window limiter, prompt budgets, model fallback chains |
| prompts embedded pytest timings, so reruns missed the answer cache | volatile output (timings, addresses, temp paths) normalised |
| doctest-style examples (`>>> ByteSize()("5k")`) were not checked | `>>>` examples executed and corrected too |
| NVIDIA NIM free endpoint: minutes per answer, dropped idle connections | streaming support added, then NIM dropped for Groq |
| Groq free tier: gpt-oss-120b daily token quota (~160k) exhausted after 2 tasks | slot failures recorded; run resumable next day from the answer cache |
| click's core-module areas need more context than Groq's 8k-token requests | OpenRouter provider with 32k-token requests added |
| Nemotron spent its budget on hidden reasoning (empty answers) | reasoning turned off: 30 s instead of 164 s for the same request, with equally valid edits |
| tests relied on rules the statement never gave | fairness check (stage 11) |
| models guessed at `__all__` and re-exports they were never shown | both are always included in the source excerpts |
| small models misquote long SEARCH sections and lose a correct function | definitions can be replaced or added by name, located with the AST |
| a failed SEARCH was retried blindly | the error quotes the closest real lines |
| qwen answered edit requests with tool calls | not used for code; prompts say that there are no tools |
| an instruction example claimed output click never prints | examples executed against the oracle |
| repair answers in unified-diff and V4A patch dialects | parser accepts both, with unit tests |
| model named a type `DurationParamType` and appended imports at file end | style rules in the ideation and implementation prompts |

| a repair model appended a second copy of three statement sections | verbatim repeats of a section are dropped |
| Nemotron often closes an edit with `=======` instead of `>>>>>>> REPLACE`, wasting a complete answer | parser accepts it where a block can end |
| answers cut off at the token limit were parsed as if complete | retried with a larger budget, then the next model |
| the local re-check scored correct patches 0.0 on macOS | tests the untouched repository skips on this OS are ignored there |

Rejected ideas and failed builds are listed in `evidence/REPORT.md`.

## 10. Security scope

Tasks implement ordinary library features. Tests need no network (verified with `--network none`)
and no credentials. Model keys are read from the environment or a git-ignored `.env` and are never
written to packages, logs or the answer cache. Model-written code runs as local subprocesses during the
inner loop, with every credential-like variable removed from its environment; this is not a sandbox, so
run the factory in a container or VM if you do not trust the configured models. Account ids echoed in
provider errors are redacted before they reach logs or evidence files.

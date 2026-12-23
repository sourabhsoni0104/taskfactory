# taskfactory

[![CI](https://github.com/sourabhsoni0104/taskfactory/actions/workflows/ci.yml/badge.svg)](https://github.com/sourabhsoni0104/taskfactory/actions/workflows/ci.yml)

Turns an open-source Python library into **verified coding tasks for AI agents**.

taskfactory reads a pinned release of a library, invents features it does not have, and writes each one up as a
[Harbor](https://pypi.org/project/harbor/) task: a problem statement, a Docker environment, a reference solution
and hidden tests.

Language models write the ideas, code and tests. They do not decide what ships. A task is kept only if
executed checks prove that:

- the hidden tests **fail** on the untouched repository (reward 0.0);
- they **pass** with the reference solution (reward 1.0);
- the library's own test suite stays green;
- the tests catch at least 60% of the bugs deliberately injected into the solution (mutation testing).

It then checks that the task is **fair**: a fresh model attempt sees only the problem statement, never the tests
or the solution, and has to pass. If it cannot, the statement or the tests are repaired, or the task is labelled
as unsolved.

Two libraries are set up: [click](https://github.com/pallets/click) and
[boltons](https://github.com/mahmoud/boltons). Adding another takes one TOML file.

It is built to run on free-tier models, and the pipeline itself needs only the Python standard library.

## Sample tasks

<!-- samples -->
| Task | Library | Hidden tests | Existing tests kept green | Injected bugs caught | Untouched repo | Reference solution | Solved |
|---|---|---|---|---|---|---|---|
| [Split iterable when predicate changes](tasks/boltons-split-when-change/instruction.md) | boltons | 15 | 519 | 24 of 27 | 0.0 | 1.0 | 2 of 2 |
| [ByteSize parameter type](tasks/click-byte-size/instruction.md) | click | 14 | 2,435 | 37 of 40 | 0.0 | 1.0 | 0 of 2 |
| [Add Result.output_lines property for structured output parsing](tasks/click-result-output-lines/instruction.md) | click | 14 | 2,435 | 3 of 3 | 0.0 | 1.0 | 2 of 2 |

"Solved" counts fresh attempts that saw only the statement: one answer each, no tools, no test feedback.
Full numbers, including every rejected attempt, are in [evidence/REPORT.md](evidence/REPORT.md).

## How it works

```mermaid
flowchart TD
    A[Pin repository, check its suite is green] --> B[Model proposes features]
    B --> C{New? Not in the library,<br/>upstream or earlier runs}
    C -- no --> B
    C -- yes --> D[Models write statement,<br/>solution and hidden tests]
    D --> E{Tests fail without the patch,<br/>pass with it, suite green?}
    E -- no --> F[Repair model sees the evidence] --> E
    E -- yes --> G{Mutation score at least 0.6?}
    G -- no --> H[Strengthen tests] --> E
    G -- yes --> I[Run the statement's examples,<br/>audit for unstated requirements]
    I --> S{Independent attempt from the<br/>statement alone passes?}
    S -- no --> T[Make the statement explicit<br/>or relax the test] --> S
    S -- yes --> J[Reclassify every test in the Linux image]
    J --> K[Write package, run Harbor<br/>nop = 0.0, oracle = 1.0]
```

Repair rounds are limited; an idea that never converges is rejected, logged and replaced by the next one.
[docs/DESIGN.md](docs/DESIGN.md) explains each stage and the failures that shaped it.

### Why the fairness check exists

The reference solution and the hidden tests are repaired together, so they can agree on something the statement
never says. The first ByteSize task passed every other check and was still unfair. Its tests required `5k` to be
5120 but `5KB` to be 5000, and called `convert("123")` without two arguments that click's own types require.
Independent attempts failed on exactly those points. Both rules are now in the statement.

## Quick start

You need Python 3.11+, git and, for the full checks, Docker.

```bash
git clone https://github.com/sourabhsoni0104/taskfactory.git
cd taskfactory
python3 -m taskfactory --repo click setup     # clone it, pin the release, run its test suite
python3 -m taskfactory --repo boltons setup
```

**Re-check the sample tasks** (no API key, no Docker):

```bash
python3 -m taskfactory revalidate    # nop must be 0.0 and oracle 1.0, plus mutation scores
```

**Run the real Harbor matrix** (Docker):

```bash
python3.12 -m venv .venv && .venv/bin/pip install "harbor==0.25.*"
python3 -m taskfactory validate
```

**Generate new tasks** (a free API key from OpenRouter, Groq or both):

```bash
cp .env.example .env                 # then fill in a key
python3 -m taskfactory --repo boltons run -n 1       # one task
python3 -m taskfactory --repo click run -n 5 -w 3    # five slots, three at a time
python3 -m taskfactory solve tasks/click-byte-size -k 3   # can a model solve it from the statement?
python3 -m taskfactory report                        # rebuild evidence/REPORT.md
```

| Command | What it does |
|---|---|
| `setup` | clone and pin the repository, create the test environment, check the base suite |
| `run` | generate tasks (`--archetypes a,b` to choose areas, `--no-harbor` to skip the last stage) |
| `revalidate [task ...]` | local re-check without models or Docker; exits non-zero on failure |
| `validate [task ...]` | official Harbor nop/oracle runs; exits non-zero on failure |
| `solve [task ...] -k N` | N independent attempts from the statement alone, graded by the hidden tests |
| `archetypes` | list the areas of the library that tasks are drawn from |
| `report` | rebuild the validation report |

`--repo NAME` goes before the command and defaults to click. Models and thresholds are set in
[config/factory.toml](config/factory.toml).

## Adding a library

Copy [repos/boltons.toml](repos/boltons.toml) and fill in:

1. **`[repo]`**: URL, release tag and commit, source and test directories.
2. **`[prompts]`**: a few phrases about naming, error and test conventions.
3. **`[[archetypes]]`**: the areas of the library to extend, each with its files and a few key functions.

Then run `python3 -m taskfactory --repo NAME setup`. It stops if the library's own tests do not pass. The library
needs to be pure Python, installable with `pip install -e .` and tested with pytest.

<details>
<summary>Running the factory itself in Docker</summary>

Mount the project at the same absolute path, because Harbor bind-mounts paths under it:

```bash
docker build -t taskfactory .
docker run --rm -it -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD":"$PWD" -w "$PWD" \
  --env-file .env taskfactory run -n 1
```

</details>

## What is in a task

```
tasks/<library>-<feature>/
  instruction.md            the only file the solver sees
  task.toml                 metadata, limits, separate-verifier setup
  environment/Dockerfile    the library at the base commit
  solution/                 reference patch and the script that applies it
  tests/                    verifier, hidden tests, fail_to_pass and pass_to_pass lists
```

The reward is 0 if any existing test breaks, otherwise the share of hidden tests that pass. Grading happens
in a fresh container that receives only the solver's patch, so changes to the solver's own sandbox (edited
tests, patched pytest, removed packages) do not affect the result.

## Limitations

- Most attempts are rejected, and free-tier quotas often end a run early. Expect fewer tasks than slots.
- Statements are model-written. The checks cover behaviour, not prose, so read a task before relying on it.
- An unsolved task may be hard or still underspecified. `solve` records why each attempt failed, so you can tell.
- Model-written code runs as local subprocesses during generation. API keys are removed from its
  environment, but it is not sandboxed. Use a container or VM if that matters to you.

## Development

```bash
pip install pytest pytest-xdist ruff
pytest -n auto && ruff check .
```

The tests include full builds on a tiny repository with a scripted model, so no API key or Docker is needed. CI runs
them on Python 3.11 to 3.13 and re-validates every sample task on each push.

## License

[MIT](LICENSE). Generated tasks contain excerpts of click (Pallets) and boltons (Mahmoud Hashemi), both BSD-3-Clause.

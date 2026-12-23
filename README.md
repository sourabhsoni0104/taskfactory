# taskfactory

[![CI](https://github.com/sourabhsoni0104/taskfactory/actions/workflows/ci.yml/badge.svg)](https://github.com/sourabhsoni0104/taskfactory/actions/workflows/ci.yml)

Turns an open-source repository into **verified coding tasks for AI agents**.

taskfactory reads a pinned release of [pallets/click](https://github.com/pallets/click), invents features
the library does not have, and writes each one up as a [Harbor](https://pypi.org/project/harbor/) task: a
problem statement, a Docker environment, a reference solution and hidden tests.

Language models write the ideas, code and tests. They do not decide what ships. A task is kept only if
executed checks prove that:

- the hidden tests **fail** on the untouched repository (reward 0.0);
- they **pass** with the reference solution (reward 1.0);
- click's own suite of 2,400+ tests stays green;
- the tests catch at least 60% of the bugs deliberately injected into the solution (mutation testing).

It is built to run on free-tier models, and the pipeline itself needs only the Python standard library.

## Sample tasks

<!-- samples -->
| Task | Area | Hidden tests | Existing tests kept green | Mutants caught | Untouched repo | Reference solution |
|---|---|---|---|---|---|---|
| [ByteSize parameter type](tasks/click-byte-size/instruction.md) | param type | 14 | 2,435 | 37 of 40 | 0.0 | 1.0 |
| [Add Result.output_lines property for structured output parsing](tasks/click-result-output-lines/instruction.md) | testing api | 14 | 2,435 | 3 of 3 | 0.0 | 1.0 |

Full numbers, including every rejected attempt, are in [evidence/REPORT.md](evidence/REPORT.md).

## How it works

```mermaid
flowchart TD
    A[Pin repository, check its suite is green] --> B[Model proposes features]
    B --> C{New? Not in click,<br/>upstream or earlier runs}
    C -- no --> B
    C -- yes --> D[Models write statement,<br/>solution and hidden tests]
    D --> E{Tests fail without the patch,<br/>pass with it, suite green?}
    E -- no --> F[Repair model sees the evidence] --> E
    E -- yes --> G{Mutation score at least 0.6?}
    G -- no --> H[Strengthen tests] --> E
    G -- yes --> I[Run the statement's examples,<br/>audit for unstated requirements]
    I --> J[Reclassify every test in the Linux image]
    J --> K[Write package, run Harbor<br/>nop = 0.0, oracle = 1.0]
```

Repair rounds are limited; an idea that never converges is rejected, logged and replaced by the next one.
[docs/DESIGN.md](docs/DESIGN.md) explains each stage and the failures that shaped it.

## Quick start

You need Python 3.11+, git and, for the full checks, Docker.

```bash
git clone https://github.com/sourabhsoni0104/taskfactory.git
cd taskfactory
python3 -m taskfactory setup         # clone click, pin 8.5.1, run its test suite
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

**Generate new tasks** (at least one free API key from OpenRouter, Groq or Mistral):

```bash
cp .env.example .env                 # then fill in a key
python3 -m taskfactory run -n 1      # one task
python3 -m taskfactory run -n 5 -w 3 # five slots, three at a time
python3 -m taskfactory report        # rebuild evidence/REPORT.md
```

| Command | What it does |
|---|---|
| `setup` | clone and pin the repository, create the test environment, check the base suite |
| `run` | generate tasks (`--archetypes a,b` to choose areas, `--no-harbor` to skip the last stage) |
| `revalidate [task ...]` | local re-check without models or Docker; exits non-zero on failure |
| `validate [task ...]` | official Harbor nop/oracle runs; exits non-zero on failure |
| `archetypes` | list the eight areas of click that tasks are drawn from |
| `report` | rebuild the validation report |

Models, thresholds and the pinned commit are set in [config/factory.toml](config/factory.toml).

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
tasks/click-<feature>/
  instruction.md            the only file the solver sees
  task.toml                 metadata, limits, separate-verifier setup
  environment/Dockerfile    click at the base commit
  solution/                 reference patch and the script that applies it
  tests/                    verifier, hidden tests, fail_to_pass and pass_to_pass lists
```

The reward is 0 if any existing test breaks, otherwise the share of hidden tests that pass. Grading happens
in a fresh container that receives only the solver's patch, so changes to the solver's own sandbox (edited
tests, patched pytest, removed packages) do not affect the result.

## Limitations

- Only click is supported today. Another repository needs a set of archetypes in
  `taskfactory/archetypes.py` and a pytest suite that is green at the pinned commit.
- Most attempts are rejected, and free-tier quotas often end a run early. Expect fewer tasks than slots.
- Statements are model-written. The checks cover behaviour, not prose, so read a task before relying on it.
- Model-written code runs as local subprocesses during generation. API keys are removed from its
  environment, but it is not sandboxed. Use a container or VM if that matters to you.

## Development

```bash
pip install pytest ruff
pytest && ruff check .
```

CI runs the tests on Python 3.11 to 3.13 and re-validates every sample task on each push.

## License

[MIT](LICENSE). Generated tasks contain excerpts of click, which is BSD-3-Clause licensed by Pallets.

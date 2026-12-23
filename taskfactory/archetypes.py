"""Variation strategy: feature archetypes for the target repository.

Each archetype names a distinct *behavioural axis* of the library, the modules
that own it, and anchor symbols whose real source is shown to the model. A run
of N tasks draws N different archetypes, so tasks differ in which part of the
library changes and in what kind of rule is added (conversion, validation,
rendering, dispatch, test tooling, ...), not just in wording.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Archetype:
    key: str
    title: str
    files: tuple[str, ...]
    anchors: tuple[str, ...]
    guidance: str
    examples: tuple[str, ...] = field(default_factory=tuple)


CLICK_ARCHETYPES: tuple[Archetype, ...] = (
    Archetype(
        key="param_type",
        title="A new built-in parameter type",
        files=("src/click/types.py", "src/click/__init__.py"),
        anchors=("ParamType", "IntRange", "_NumberRangeBase", "DateTime", "Choice.convert"),
        guidance=(
            "Add one new ParamType subclass to click.types, exported from the top-level click "
            "package. Specify precisely which input strings are accepted, what Python value each "
            "converts to, which inputs are rejected and the exact error text produced through "
            "self.fail(...), how already-converted Python values are passed through, the metavar "
            "shown in help, and what to_info_dict() reports."
        ),
        examples=("a duration type parsing '1h30m'", "a byte-size type parsing '10MiB'", "a key=value pair type"),
    ),
    Archetype(
        key="param_constraints",
        title="Cross-parameter validation rules",
        files=("src/click/core.py",),
        anchors=("Command.__init__", "Command.parse_args", "Parameter.handle_parse_result", "Option.__init__",
                 "Parameter.__init__"),
        guidance=(
            "Add a declarative rule that relates two or more parameters of one command and is "
            "enforced while parsing (after values are resolved, before the callback runs). "
            "Specify the new keyword argument(s), how the rule treats defaults, environment "
            "variables and default_map values, the exact UsageError/BadParameter message, and "
            "the exit code seen through CliRunner."
        ),
        examples=("options that require one another", "mutually exclusive options", "at-least-one-of groups"),
    ),
    Archetype(
        key="help_rendering",
        title="Help-screen rendering",
        files=("src/click/core.py", "src/click/formatting.py"),
        anchors=("Command.format_help", "Command.format_options", "Option.get_help_extra",
                 "Option.get_help_record", "HelpFormatter.write_dl", "Group.format_commands"),
        guidance=(
            "Change or extend what `--help` prints, controlled by a new opt-in keyword so the "
            "default output stays byte-for-byte identical. Specify the exact text and placement "
            "of every new element (section headings, ordering, markers) so it can be asserted "
            "on CliRunner output."
        ),
        examples=("grouping options under custom headings", "showing choices inline", "an epilog of examples"),
    ),
    Archetype(
        key="command_dispatch",
        title="Sub-command resolution in groups",
        files=("src/click/core.py",),
        anchors=("Group.__init__", "Group.resolve_command", "Group.get_command", "Group.list_commands",
                 "Group.add_command", "Group.format_commands"),
        guidance=(
            "Change how a Group finds, lists or names its sub-commands, behind a new opt-in "
            "keyword on Group (and the group/command decorators where relevant). Specify "
            "resolution precedence, ambiguity handling with the exact error text, how the "
            "feature shows up (or not) in help listings, and interaction with chained groups."
        ),
        examples=("command aliases", "unique-prefix matching", "case-insensitive command names"),
    ),
    Archetype(
        key="testing_api",
        title="Testing utilities (CliRunner / Result)",
        files=("src/click/testing.py",),
        anchors=("Result", "Result.__init__", "Result.output", "CliRunner.invoke", "CliRunner.__init__"),
        guidance=(
            "Extend click.testing so users can write clearer tests of their CLIs. Specify new "
            "methods/properties/arguments, their return types, behaviour when the command "
            "raised or exited non-zero, and exact assertion/error messages."
        ),
        examples=("Result.output_lines", "assertion helpers on Result", "invoke with a timeout or cwd"),
    ),
    Archetype(
        key="terminal_ui",
        title="Prompts, confirmations and styling",
        files=("src/click/termui.py",),
        anchors=("prompt", "confirm", "style", "unstyle", "secho"),
        guidance=(
            "Add an opt-in capability to an interactive or styling helper in click.termui. "
            "Behaviour must be fully testable through CliRunner(input=...) or by calling the "
            "function directly; specify prompt text, retries, accepted answers, and the exact "
            "output written."
        ),
        examples=("confirm() with custom yes/no words", "prompt() with a choice shortcut", "style() with a new attribute"),
    ),
    Archetype(
        key="value_sources",
        title="Environment variables and default resolution",
        files=("src/click/core.py",),
        anchors=("Parameter.resolve_envvar_value", "Option.resolve_envvar_value", "Parameter.value_from_envvar",
                 "Option.value_from_envvar", "Context.lookup_default", "Parameter.consume_value"),
        guidance=(
            "Change where parameter values can come from or how they are combined (environment "
            "variables, default_map, defaults), behind a new opt-in keyword. Specify precedence "
            "against the command line, how ParameterSource reports the origin, and how help "
            "with show_envvar/show_default displays it."
        ),
        examples=("a per-option envvar prefix", "envvar value transforms", "default_map with dotted keys"),
    ),
    Archetype(
        key="shell_completion",
        title="Shell completion behaviour",
        files=("src/click/shell_completion.py", "src/click/types.py", "src/click/core.py"),
        anchors=("ShellComplete.get_completions", "_resolve_incomplete", "CompletionItem", "Choice.shell_complete",
                 "Command.shell_complete"),
        guidance=(
            "Change which completion candidates are produced, testable through "
            "ShellComplete(...).get_completions(args, incomplete) without a real shell. "
            "Specify ordering, filtering and the help text attached to each CompletionItem."
        ),
        examples=("completion of option values from a callback with descriptions", "hidden command completion"),
    ),
)


def archetypes_for(repo_name: str) -> tuple[Archetype, ...]:
    if repo_name == "pallets/click":
        return CLICK_ARCHETYPES
    raise ValueError(f"no archetype profile for {repo_name}")


def plan_slots(repo_name: str, n: int, used_counts: dict[str, int], only: list[str] | None = None) -> list[Archetype]:
    """Pick n distinct archetypes, least-used first, keeping declaration order on ties."""
    known = {a.key for a in archetypes_for(repo_name)}
    if unknown := sorted(set(only or ()) - known):
        raise ValueError(f"unknown archetypes {unknown}; choose from {sorted(known)}")
    if n < 1:
        raise ValueError("count must be at least 1")
    pool = [a for a in archetypes_for(repo_name) if not only or a.key in only]
    order = sorted(range(len(pool)), key=lambda i: (used_counts.get(pool[i].key, 0), i))
    picked = [pool[i] for i in order[:n]]
    if len(picked) < n:
        raise ValueError(f"only {len(picked)} archetypes available for {n} slots")
    return picked

import pytest

import click
from click.testing import CliRunner


def test_output_lines_returns_list_of_str(runner):
    @click.command()
    def cli():
        click.echo("hello")
        click.echo("world")

    result = runner.invoke(cli, [])
    assert not result.exception
    lines = result.output_lines
    assert isinstance(lines, list)
    assert all(isinstance(line, str) for line in lines)
    assert lines == ["hello", "world"]


def test_output_lines_splitlines_semantics(runner):
    @click.command()
    def cli():
        click.echo("a\nb\rc\r\nd")

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output_lines == ["a", "b", "c", "d"]


def test_output_lines_trailing_empty_lines_preserved(runner):
    @click.command()
    def cli():
        click.echo("a\n\n", nl=False)

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output_lines == ["a", ""]


def test_output_lines_empty_string_returns_empty_list(runner):
    @click.command()
    def cli():
        pass

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output == ""
    assert result.output_lines == []


def test_output_lines_not_cached(runner):
    @click.command()
    def cli():
        click.echo("original")

    result = runner.invoke(cli, [])
    assert not result.exception
    first = result.output_lines
    assert first == ["original"]

    # The property is not cached: each access returns a brand-new list
    # instance, so mutating one does not affect subsequent accesses.
    second = result.output_lines
    assert second == ["original"]
    assert first is not second
    first.append("mutated")
    third = result.output_lines
    assert third == ["original"]


def test_output_lines_new_list_instance_each_access(runner):
    @click.command()
    def cli():
        click.echo("test")

    result = runner.invoke(cli, [])
    assert not result.exception
    first = result.output_lines
    second = result.output_lines
    assert first is not second
    assert first == second


def test_output_lines_mutation_does_not_affect_subsequent_access(runner):
    @click.command()
    def cli():
        click.echo("line1")
        click.echo("line2")

    result = runner.invoke(cli, [])
    assert not result.exception
    lines = result.output_lines
    lines.append("mutated")
    lines[0] = "changed"
    assert result.output_lines == ["line1", "line2"]


def test_output_lines_no_whitespace_normalization(runner):
    @click.command()
    def cli():
        click.echo("  leading spaces")
        click.echo("trailing spaces  ")
        click.echo("\ttab")

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output_lines == ["  leading spaces", "trailing spaces  ", "\ttab"]


def test_output_lines_does_not_affect_other_attributes(runner):
    @click.command()
    def cli():
        click.echo("hello")

    result = runner.invoke(cli, [])
    assert not result.exception
    _ = result.output_lines
    assert result.output == "hello\n"
    assert result.stdout == "hello\n"
    assert result.stderr == ""


def test_output_lines_example_one(runner):
    @click.command()
    def cli():
        click.echo("Line 1")
        click.echo("Line 2")
        click.echo("")

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output_lines == ["Line 1", "Line 2", ""]


def test_output_lines_example_two(runner):
    @click.command()
    def cli():
        click.echo("No trailing newline", nl=False)

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output_lines == ["No trailing newline"]


def test_output_lines_property_is_read_only(runner):
    @click.command()
    def cli():
        click.echo("test")

    result = runner.invoke(cli, [])
    assert not result.exception
    with pytest.raises(AttributeError):
        result.output_lines = ["new", "value"]


def test_output_lines_multiple_lines_with_mixed_separators(runner):
    @click.command()
    def cli():
        click.echo("first")
        click.echo("second")
        click.echo("third")

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output_lines == ["first", "second", "third"]


def test_output_lines_single_line_no_newline(runner):
    @click.command()
    def cli():
        click.echo("single", nl=False)

    result = runner.invoke(cli, [])
    assert not result.exception
    assert result.output_lines == ["single"]

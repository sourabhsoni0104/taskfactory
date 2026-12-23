import re

import pytest

import click
from click.testing import CliRunner


def test_byte_size_is_param_type_subclass():
    """Rule 1: ByteSize is a subclass of ParamType with name='byte-size'."""
    bs = click.ByteSize()
    assert isinstance(bs, click.ParamType)
    assert bs.name == "byte-size"


def test_byte_size_convert_int_unchanged():
    """Rule 2: convert accepts an int and returns it unchanged."""
    bs = click.ByteSize()
    assert bs.convert(12345) == 12345
    assert bs.convert(0) == 0
    assert bs.convert(1) == 1


def test_byte_size_convert_plain_bytes():
    """Rule 3: no suffix means bytes."""
    bs = click.ByteSize()
    assert bs.convert("123") == 123
    assert bs.convert("0") == 0
    assert bs.convert("1") == 1


def test_byte_size_convert_units():
    """Rule 3: supported units B, KB, KiB, MB, MiB, GB, GiB, TB, TiB, PB, PiB, EB, EiB, ZB, ZiB, YB, YiB."""
    bs = click.ByteSize()
    # B
    assert bs.convert("1B") == 1
    assert bs.convert("1b") == 1
    # KB / KiB
    assert bs.convert("1KB") == 1000
    assert bs.convert("1KiB") == 1024
    assert bs.convert("5k") == 5120
    # MB / MiB
    assert bs.convert("1MB") == 1000000
    assert bs.convert("1MiB") == 1048576
    assert bs.convert("10MiB") == 10485760
    # GB / GiB
    assert bs.convert("1GB") == 1000000000
    assert bs.convert("1GiB") == 1073741824
    # TB / TiB
    assert bs.convert("1TB") == 1000000000000
    assert bs.convert("1TiB") == 1099511627776
    # PB / PiB
    assert bs.convert("1PB") == 1000000000000000
    assert bs.convert("1PiB") == 1125899906842624
    # EB / EiB
    assert bs.convert("1EB") == 1000000000000000000
    assert bs.convert("1EiB") == 1152921504606846976
    # ZB / ZiB
    assert bs.convert("1ZB") == 1000000000000000000000
    assert bs.convert("1ZiB") == 1180591620717411303424
    # YB / YiB
    assert bs.convert("1YB") == 1000000000000000000000000
    assert bs.convert("1YiB") == 1208925819614629174706176


def test_byte_size_convert_decimal_rounds_down():
    """Rule 4: decimal values are multiplied by unit factor and rounded down."""
    bs = click.ByteSize()
    assert bs.convert("2.5GiB") == 2684354560
    assert bs.convert("1.5KB") == 1500
    assert bs.convert("0.5MiB") == 524288
    assert bs.convert("1.999B") == 1


def test_byte_size_convert_returns_int():
    """Rule 5: conversion returns int."""
    bs = click.ByteSize()
    result = bs.convert("10MiB")
    assert isinstance(result, int)
    result = bs.convert("123")
    assert isinstance(result, int)
    result = bs.convert("2.5GiB")
    assert isinstance(result, int)


def test_byte_size_invalid_string_raises_bad_parameter():
    """Rule 6: invalid strings cause BadParameter with exact message."""
    bs = click.ByteSize()
    with pytest.raises(click.BadParameter) as exc_info:
        bs.convert("bad")
    assert str(exc_info.value) == "'bad' is not a valid byte size"

    with pytest.raises(click.BadParameter) as exc_info:
        bs.convert("12.34.56")
    assert str(exc_info.value) == "'12.34.56' is not a valid byte size"

    with pytest.raises(click.BadParameter) as exc_info:
        bs.convert("")
    assert str(exc_info.value) == "'' is not a valid byte size"

    with pytest.raises(click.BadParameter) as exc_info:
        bs.convert("12.34.56")
    assert str(exc_info.value) == "'12.34.56' is not a valid byte size"


def test_byte_size_get_metavar():
    """Rule 7: get_metavar returns 'SIZE'."""
    bs = click.ByteSize()
    assert bs.get_metavar() == "SIZE"


def test_byte_size_to_info_dict():
    """Rule 8: to_info_dict includes param_type and name."""
    bs = click.ByteSize()
    info = bs.to_info_dict()
    assert info["param_type"] == "ByteSize"
    assert info["name"] == "byte-size"


def test_byte_size_usable_in_option():
    """Rule 9: ByteSize can be used as an option type."""
    runner = CliRunner()

    @click.command()
    @click.option("--size", type=click.ByteSize(), default=0)
    def cli(size):
        click.echo(f"size={size}")

    result = runner.invoke(cli, ["--size", "10MiB"])
    assert result.exit_code == 0
    assert "size=10485760" in result.output

    result = runner.invoke(cli, ["--size", "5k"])
    assert result.exit_code == 0
    assert "size=5120" in result.output

    result = runner.invoke(cli, ["--size", "123"])
    assert result.exit_code == 0
    assert "size=123" in result.output


def test_byte_size_usable_in_argument():
    """Rule 9: ByteSize can be used as an argument type."""
    runner = CliRunner()

    @click.command()
    @click.argument("size", type=click.ByteSize())
    def cli(size):
        click.echo(f"size={size}")

    result = runner.invoke(cli, ["10MiB"])
    assert result.exit_code == 0
    assert "size=10485760" in result.output

    result = runner.invoke(cli, ["5k"])
    assert result.exit_code == 0
    assert "size=5120" in result.output


def test_byte_size_invalid_via_cli_exit_code():
    """Error handling: invalid input via CliRunner gives exit code 2."""
    runner = CliRunner()

    @click.command()
    @click.option("--size", type=click.ByteSize(), default=0)
    def cli(size):
        click.echo(f"size={size}")

    result = runner.invoke(cli, ["--size", "bad"])
    assert result.exit_code == 2
    assert "'bad' is not a valid byte size" in result.output


def test_byte_size_case_insensitive():
    """Rule 3: unit matching is case-insensitive."""
    bs = click.ByteSize()
    assert bs.convert("10mib") == 10485760
    assert bs.convert("10MIB") == 10485760
    assert bs.convert("10MiB") == 10485760
    assert bs.convert("5k") == 5120
    assert bs.convert("5K") == 5120
    assert bs.convert("5kb") == 5000
    assert bs.convert("5KB") == 5000
    assert bs.convert("5kib") == 5120
    assert bs.convert("5KIB") == 5120


def test_byte_size_alias_accessible():
    """Public API: click.ByteSize is accessible and callable."""
    assert hasattr(click, "ByteSize")
    bs = click.ByteSize()
    assert isinstance(bs, click.ParamType)
    assert bs.name == "byte-size"
    # Also verify it's the same class as click.types.ByteSize
    assert click.ByteSize is click.types.ByteSize

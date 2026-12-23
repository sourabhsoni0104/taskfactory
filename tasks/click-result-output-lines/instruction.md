# Add Result.output_lines property for structured output parsing

## Background
Testing command‑line interfaces that emit multi‑line output often requires splitting the captured output into individual lines. The existing `Result.output` property returns the raw mixed stream, forcing users to call `splitlines()` manually. Introducing a dedicated `output_lines` property provides a cleaner, discoverable API for asserting on specific lines without extra boilerplate.

## Required behaviour
1. `Result.output_lines` is a read‑only property returning a `list[str]`.  
2. The list is produced by calling `self.output.splitlines()` on each access.  
3. `splitlines()` semantics are used: it recognises `\n`, `\r\n`, and `\r` as line separators.  
4. Trailing empty lines are preserved. For example, `"a\n\n"` yields `["a", ""]`.  
5. If `self.output` is the empty string, `output_lines` returns an empty list `[]`.  
6. The property is **not cached**; each access recomputes the list to reflect any future mutation of `self.output`.  
7. The returned list is a **new list instance** every time; mutating it does not affect subsequent accesses.  
8. No whitespace normalization or trimming is performed; lines are returned exactly as they appear in `self.output`. For example, a line containing leading spaces such as `"  leading spaces"` is returned verbatim as `"  leading spaces"`, and a line containing trailing spaces such as `"trailing spaces  "` is returned verbatim as `"trailing spaces  "`.  
9. The property does **not** affect or depend on any other `Result` attributes (`stdout`, `stderr`, `output`).  
10. The implementation must reside in `src/click/testing.py` and be exported as part of the public API of `click.testing`.

## Public API
```python
# src/click/testing.py
class Result:
    @property
    def output_lines(self) -> list[str]:
        ...
```
The property is added to the existing `Result` class and is automatically available when importing `click.testing`.

## Error handling
No new errors are introduced. The property simply returns a list; if `self.output` is `None` (which should never happen in normal use), it is treated as an empty string. No exceptions are raised, and no exit codes are affected.

## Examples
```python
import click
from click.testing import CliRunner

@click.command()
def cli():
    click.echo("Line 1")
    click.echo("Line 2")
    click.echo("")  # empty line

result = CliRunner().invoke(cli, [])
assert result.output_lines == ["Line 1", "Line 2", ""]
```

```python
@click.command()
def cli():
    click.echo("No trailing newline", nl=False)

result = CliRunner().invoke(cli, [])
assert result.output_lines == ["No trailing newline"]
```

## Constraints
- Backward compatibility: existing code that accesses `Result.output` or other attributes continues to work unchanged.  
- No new dependencies are added.  
- All existing tests in the repository must still pass.  
- Do not modify any tests; only add the new property in `src/click/testing.py`.

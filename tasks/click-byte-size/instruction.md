# ByteSize parameter type

## Background  
Many command‑line tools need to accept size limits or offsets.  Writing a custom conversion for each tool is error‑prone and produces inconsistent error messages.  A built‑in `click.ByteSize` type provides a single, well‑tested implementation that parses human‑readable size strings into an integer number of bytes.

## Required behaviour  
1. `ByteSize` is a subclass of `ParamType[int, str]` with `name = 'byte-size'`.  
2. `convert` accepts an `int` and returns it unchanged.  
3. `convert` accepts a `str` that matches the case‑insensitive regex  
   `^\d+(?:\.\d+)?[bBkKmMgGtTpPeEzZyY]?i?[bB]?$`.  
   The optional suffix is a unit; supported units are  
   `B, KB, KiB, MB, MiB, GB, GiB, TB, TiB, PB, PiB, EB, EiB, ZB, ZiB, YB, YiB`.  
   If the suffix is omitted, bytes are assumed.  
   `KB`, `MB`, … are powers of 1000 (`5KB` is 5000). `KiB`, `MiB`, … and a prefix without `B` (`k`, `M`, …) are powers
   of 1024 (`5KiB` and `5k` are both 5120).  
   The regex must accept decimal numbers with a unit suffix, e.g. **`0.5MiB`**.  
4. The numeric part may be an integer or a decimal.  If decimal, it is multiplied by the unit factor and rounded **down** to the nearest integer.  
5. The conversion returns the total number of bytes as an `int`.  
6. Invalid strings cause `self.fail` with the message  
   `"'{}' is not a valid byte size".format(value)` where `value` is the original input.  
7. `get_metavar` returns `'SIZE'`.  
8. `to_info_dict` must return a dictionary that **includes at least** the keys  
   `{"param_type": "ByteSize", "name": "byte-size"}`.  
9. The `ByteSize` type must be usable as the `type` argument for both `click.option` and `click.argument` (i.e., it can be used like any other click type for options and arguments).  
10. When the type is not used, the library’s behaviour remains unchanged.  

## Public API  
- `click.types.ByteSize` – the class defined in `src/click/types.py`.  
- `click.ByteSize` – a convenience alias exported in `src/click/__init__.py`.  
  Both are callable to create a new instance: `ByteSize()`.  
- `ByteSize.convert(value, param=None, ctx=None)` and `ByteSize.get_metavar(param=None, ctx=None)`: unlike the other
  parameter types, `param` and `ctx` are optional, so both methods can be called directly.  

## Error handling  
- On invalid input, `convert` raises `click.BadParameter` with the exact message  
  `"'<value>' is not a valid byte size"`.  
- When invoked via `click.testing.CliRunner`, the exit code is `2` (standard click error exit).  

## Examples  
```python
>>> from click import ByteSize
>>> ByteSize()("10MiB")
10485760
>>> ByteSize()("5k")
5120
>>> ByteSize()("123")
123
>>> ByteSize()("2.5GiB")
2684354560
>>> ByteSize()("bad")
BadParameter: Invalid value: 'bad' is not a valid byte size
```

## Constraints  
- Backward compatibility: existing code that does not reference `ByteSize` must continue to work exactly as before.  
- No new dependencies are introduced.  
- All existing tests must continue to pass.  
- Only `src/click/types.py` and `src/click/__init__.py` are modified; no other files are touched.

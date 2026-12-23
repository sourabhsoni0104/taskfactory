# Split iterable when predicate changes
## Background
Users often need to partition a stream into runs of equal key (e.g. split log lines by log level, or sensor readings by state) without materialising the whole input. `itertools.groupby` requires the caller to consume each group immediately; returning plain lists is more convenient and matches the existing `chunked_iter`/`chunked` pattern.

## Required behaviour
1. `key` defaults to identity (`lambda x: x`); it can be a callable or a string attribute name (like `bucketize`).
2. `split_when_iter` returns a generator that yields `list` chunks; `split_when` consumes that generator and returns `list[list]`.
3. Empty input yields no chunks (empty iterator / empty list).
4. One-shot iterables are supported because the implementation reads sequentially and only buffers the current chunk.
5. A new chunk starts whenever `key(current_item) != key(previous_item)`; the first item always starts the first chunk.
6. If `key` raises an exception, that exception propagates immediately; no partial chunks are yielded after the failure.
7. Invalid `key` (neither callable nor str) raises `TypeError` with message: `expected key to be callable or a string, not {type!r}`.
8. `split_when` is equivalent to `list(split_when_iter(...))`; no extra buffering.

## Public API
- `boltons.iterutils.split_when_iter(iterable, key=None)` → generator yielding `list`
- `boltons.iterutils.split_when(iterable, key=None)` → `list[list]`
Both functions are added to `boltons/iterutils.py` and exported from the module.

## Error handling
- `TypeError: expected key to be callable or a string, not {type!r}` when `key` is not `None`, callable, or `str`.

## Examples
```python
# Basic numeric runs
list(split_when_iter([1, 1, 2, 2, 2, 1]))
# [[1, 1], [2, 2, 2], [1]]

# String attribute key
from collections import namedtuple
Event = namedtuple('Event', 'level msg')
evts = [Event('INFO', 'a'), Event('INFO', 'b'), Event('ERROR', 'c'), Event('ERROR', 'd')]
split_when(evts, key='level')
# [[Event('INFO', 'a'), Event('INFO', 'b')], [Event('ERROR', 'c'), Event('ERROR', 'd')]]
```

## Constraints
- Backward compatible: existing behaviour unchanged when the feature is unused.
- No new dependencies.
- All existing tests must continue to pass.
- Do not edit existing tests.

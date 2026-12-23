import pytest
from boltons import iterutils


def test_split_when_iter_basic_numeric_runs():
    result = list(iterutils.split_when_iter([1, 1, 2, 2, 2, 1]))
    assert result == [[1, 1], [2, 2, 2], [1]]


def test_split_when_string_attribute_key():
    from collections import namedtuple
    Event = namedtuple('Event', 'level msg')
    evts = [Event('INFO', 'a'), Event('INFO', 'b'), Event('ERROR', 'c'), Event('ERROR', 'd')]
    result = iterutils.split_when(evts, key='level')
    assert result == [
        [Event('INFO', 'a'), Event('INFO', 'b')],
        [Event('ERROR', 'c'), Event('ERROR', 'd')]
    ]


def test_split_when_iter_empty_input():
    result = list(iterutils.split_when_iter([]))
    assert result == []


def test_split_when_empty_input():
    result = iterutils.split_when([])
    assert result == []


def test_split_when_iter_one_shot_iterable():
    def gen():
        yield 1
        yield 1
        yield 2
        yield 2
    result = list(iterutils.split_when_iter(gen()))
    assert result == [[1, 1], [2, 2]]


def test_split_when_new_chunk_on_key_change():
    result = list(iterutils.split_when_iter([1, 2, 2, 3, 3, 3, 2]))
    assert result == [[1], [2, 2], [3, 3, 3], [2]]


def test_split_when_iter_key_exception_propagates():
    def bad_key(x):
        if x == 3:
            raise ValueError("bad key")
        return x
    with pytest.raises(ValueError, match="bad key"):
        list(iterutils.split_when_iter([1, 2, 3, 4], key=bad_key))


def test_split_when_key_exception_propagates():
    def bad_key(x):
        if x == 3:
            raise ValueError("bad key")
        return x
    with pytest.raises(ValueError, match="bad key"):
        iterutils.split_when([1, 2, 3, 4], key=bad_key)


def test_split_when_iter_invalid_key_type():
    with pytest.raises(TypeError, match="expected key to be callable or a string, not <class 'int'>"):
        list(iterutils.split_when_iter([1, 2, 3], key=123))


def test_split_when_invalid_key_type():
    with pytest.raises(TypeError, match="expected key to be callable or a string, not <class 'int'>"):
        iterutils.split_when([1, 2, 3], key=123)


def test_split_when_equivalent_to_list_split_when_iter():
    data = [1, 1, 2, 2, 2, 1]
    iter_result = list(iterutils.split_when_iter(data))
    direct_result = iterutils.split_when(data)
    assert iter_result == direct_result


def test_split_when_iter_callable_key():
    result = list(iterutils.split_when_iter([1, 2, 3, 4, 5], key=lambda x: x % 2))
    assert result == [[1], [2], [3], [4], [5]]


def test_split_when_iter_default_identity_key():
    result = list(iterutils.split_when_iter(['a', 'a', 'b', 'b', 'a']))
    assert result == [['a', 'a'], ['b', 'b'], ['a']]


def test_split_when_iter_single_element():
    result = list(iterutils.split_when_iter([42]))
    assert result == [[42]]


def test_split_when_single_element():
    result = iterutils.split_when([42])
    assert result == [[42]]

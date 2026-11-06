"""Bound compiled expressions for the briefing's large rule set.

The classifier uses more patterns than the standard module's small cache.
Recompiling Korean character classes on each article dominated live runtime.
Cache immutable compiled patterns only, never article matches or mutable data.
"""
from functools import lru_cache
import re as _re
from re import DOTALL, I, IGNORECASE, Match, Pattern, escape


@lru_cache(maxsize=4096)
def compile(pattern, flags=0):
    return _re.compile(pattern, flags)


def search(pattern, string, flags=0):
    return compile(pattern, flags).search(string)


def match(pattern, string, flags=0):
    return compile(pattern, flags).match(string)


def fullmatch(pattern, string, flags=0):
    return compile(pattern, flags).fullmatch(string)


def findall(pattern, string, flags=0):
    return compile(pattern, flags).findall(string)


def finditer(pattern, string, flags=0):
    return compile(pattern, flags).finditer(string)


def split(pattern, string, maxsplit=0, flags=0):
    return compile(pattern, flags).split(string, maxsplit)


def sub(pattern, repl, string, count=0, flags=0):
    return compile(pattern, flags).sub(repl, string, count)

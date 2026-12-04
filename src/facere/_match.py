"""Facere's own path patterns: `*` matches within one part of a path, `**` as a whole part matches any number of parts, `?`, `[`, and `]` are reserved, and `\\` fails, since only `/` separates parts, so a pattern matches alike on every OS."""

import functools
import os
import re
from pathlib import PurePosixPath

_RESERVED = "?[]"
_BACKSLASH = "\\"
_ANY_PARTS = "**"


def validate_pattern(caller: str, pattern: object) -> tuple[str, ...]:
    """Return the parts of `pattern`, a pattern relative to the root with `/`, raising ValueError for `caller`, the public function given it, where it is no such pattern."""
    if not isinstance(pattern, str) or not pattern:
        raise ValueError(f"{caller} takes patterns relative to the root, not {pattern!r}")
    parts = PurePosixPath(pattern).parts
    if os.path.isabs(pattern) or pattern.startswith("/") or ".." in parts or not parts:
        raise ValueError(f"{caller} takes patterns under the root, not {pattern!r}")
    reserved = next((char for char in pattern if char in _RESERVED), None)
    if reserved is not None:
        raise ValueError(
            f"{caller} got {pattern!r}, which holds {reserved!r}, though ?, [, and ] are reserved for later syntax"
        )
    if _BACKSLASH in pattern:
        raise ValueError(
            f"{caller} got {pattern!r}, which holds {_BACKSLASH!r}, though only / separates the parts of a pattern on every OS"
        )
    if any(_ANY_PARTS in part and part != _ANY_PARTS for part in parts):
        raise ValueError(f"{caller} got {pattern!r}, though ** stands only as a whole part")
    return parts


def matches_directory(parts: tuple[str, ...], path: str) -> bool:
    """Say whether the directory `path`, relative to the root with `/`, matches the pattern whose parts validate_pattern returned."""
    return _matches(parts, tuple(path.split("/")))


def _matches(parts: tuple[str, ...], names: tuple[str, ...]) -> bool:
    if not parts:
        return not names
    first, rest = parts[0], parts[1:]
    if first == _ANY_PARTS:
        return any(_matches(rest, names[skipped:]) for skipped in range(len(names) + 1))
    if not names or _compile_part(first).fullmatch(names[0]) is None:
        return False
    return _matches(rest, names[1:])


@functools.cache
def _compile_part(part: str) -> re.Pattern[str]:
    return re.compile(".*".join(re.escape(piece) for piece in part.split("*")), re.DOTALL)

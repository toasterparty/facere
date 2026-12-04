"""The grammar of rule, task, group, and scope names, dotted parts of letters, digits, `_`, and `-`, and of the targets naming them on the command line, and what each name builds."""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, NamedTuple

from facere._context import FacPy, GroupDeclaration, Location, calc_path_key

if TYPE_CHECKING:
    from facere._define import Definition

_NAME_PART = re.compile(r"[A-Za-z0-9_-]+")
_WILDCARD = "*"
_FILE_SEPARATOR = "::"


class ScopeEntry(NamedTuple):
    """A scope of the project: its target `name`, as calc_target returns it, whether it is a default of the scope holding it, and the first `member` lying in it, as messages show it, at `location`."""

    name: str
    is_default: bool
    member: str
    location: Location


class Group(NamedTuple):
    """A group of the project: its `target`, as calc_target returns it, the `targets` it names, as typed on the command line, which resolve within the scope `space`, as find_space returns one, and whether it is a default of the scope holding it, declared at `location` and `origin`, as a GroupDeclaration is."""

    target: str
    targets: tuple[str, ...]
    space: tuple[str, ...]
    is_default: bool
    location: Location
    origin: Location

    @property
    def label(self) -> str:
        return f"group '{self.target}'"


class TargetKind(enum.Enum):
    """How a command-line target names what it builds: by a dotted `NAME` from the root's scope, by a fac.py's path and a `FILE_NAME` within it, or by a `PATH`."""

    FILE_NAME = enum.auto()
    NAME = enum.auto()
    PATH = enum.auto()


class ParsedTarget(NamedTuple):
    """A command-line target `text`, of `kind`. For a NAME or FILE_NAME, `name` is the dotted name or pattern, `fac_py` the path before `::`, or None for a NAME, and `key` the text inside a trailing `[key]`, or None. For a PATH, `name` is the path as typed."""

    kind: TargetKind
    fac_py: str | None
    name: str
    key: str | None
    text: str


class TargetError(ValueError):
    """A command-line target that the name grammar rejects."""


class Names:
    """The names of a project's definitions, groups, and scopes, resolving a dotted name or `*` pattern within a scope to the definitions and groups it builds, leaving each group for the caller to expand through its targets.

    A definition's name builds every definition of that name, and a group's name the group. A scope's name builds its defaults, each resolved likewise, else every rule whose name lies in it, nested scopes and subdirectories included, and no task or group. A fac.py whose directory gives no name part holds names of its own, reached through find_space.
    """

    __slots__ = ("_definitions", "_groups", "_members", "_named", "_spaces")

    def __init__(
        self,
        fac_pys: Iterable[FacPy],
        definitions: Iterable[Definition],
        empty_names: Iterable[str],
        groups: Iterable[Group],
        scopes: Mapping[str, ScopeEntry],
    ) -> None:
        """Hold `definitions`, `groups`, and `scopes`, from the `fac_pys` that declared them, and `empty_names`, the dotted names of rules whose each= is empty, which build nothing. Names are unique across definitions, groups, and scopes, as collection validates."""
        self._spaces = {calc_path_key(fac_py.relative): _calc_space(fac_py) for fac_py in fac_pys}
        self._definitions = [
            (_split_target(definition.target), definition) for definition in definitions
        ]
        scope_defaults = {_split_target(name): entry.is_default for name, entry in scopes.items()}
        self._members: dict[tuple[str, ...], bool] = {}
        self._named: dict[tuple[str, ...], list[Definition]] = {}
        self._groups: dict[tuple[str, ...], Group] = {}
        for key, definition in self._definitions:
            self._add_scopes(key, scope_defaults)
            self._members[key] = self._members.get(key, False) or definition.is_default
            self._named.setdefault(key, []).append(definition)
        for name in empty_names:
            key = _split_target(name)
            self._members.setdefault(key, False)
            self._named.setdefault(key, [])
        for group in groups:
            key = _split_target(group.target)
            self._add_scopes(key, scope_defaults)
            self._members[key] = group.is_default
            self._groups[key] = group
        for key, is_default in scope_defaults.items():
            self._members.setdefault(key, is_default)

    def _add_scopes(
        self, key: tuple[str, ...], scope_defaults: Mapping[tuple[str, ...], bool]
    ) -> None:
        """Add each scope holding the member `key` that is not yet a member, so members keep the order of their first definition."""
        for end in range(1, len(key)):
            if key[:end] in scope_defaults:
                self._members.setdefault(key[:end], scope_defaults[key[:end]])

    def find_space(self, fac_py: str) -> tuple[str, ...] | None:
        """Return the scope that names in `fac_py`, a fac.py's path relative to the root as normalize returns it, resolve within, or None where no fac.py loaded there."""
        return self._spaces.get(calc_path_key(fac_py))

    def resolve(self, space: tuple[str, ...], name: str) -> list[Definition | Group] | None:
        """Return the definitions and groups that `name`, a dotted name or pattern parse_target accepts, builds within the scope `space`, in order and each once, or None where it names nothing."""
        parts = (*space, *name.split("."))
        if is_pattern(name):
            matches = [key for key in self._members if _matches(parts, key)]
        else:
            matches = [parts] if parts in self._members else []
        if not matches:
            return None
        return list(dict.fromkeys(found for key in matches for found in self._expand(key)))

    def resolve_defaults(self) -> list[Definition | Group]:
        """Return what a bare `fac` builds: the root scope's defaults, else every rule."""
        return list(dict.fromkeys(self._expand(())))

    def _expand(self, key: tuple[str, ...]) -> list[Definition | Group]:
        group = self._groups.get(key)
        if group is not None:
            return [group]
        named = self._named.get(key)
        if named is not None:
            return list(named)
        depth = len(key)
        defaults = [
            member
            for member, is_default in self._members.items()
            if is_default and len(member) == depth + 1 and member[:depth] == key
        ]
        if defaults:
            return [found for member in defaults for found in self._expand(member)]
        return [
            definition
            for member, definition in self._definitions
            if not definition.is_task and member[:depth] == key
        ]


def is_name_part(text: str) -> bool:
    """Say whether `text` is one part of a dotted name."""
    return _NAME_PART.fullmatch(text) is not None


def find_invalid_char(text: str) -> str | None:
    """Return the first character of `text` that no name part holds, or None."""
    invalid = _NAME_PART.sub("", text)
    return invalid[0] if invalid else None


def join_name(parts: Iterable[str]) -> str:
    """Return the dotted name of `parts`, each one name part."""
    return ".".join(parts)


def calc_target(fac_py: str, scope: tuple[str, ...] | None, name: str) -> str:
    """Return the target naming `name`, dotted, within the fac.py at `fac_py`, relative to the root, whose directory gives the name parts `scope`, or None where it gives none: the full dotted name, else `fac_py::name`."""
    if scope is None:
        return f"{fac_py}{_FILE_SEPARATOR}{name}"
    return join_name((*scope, name))


def _calc_space(fac_py: FacPy) -> tuple[str, ...]:
    """Return the scope the names in `fac_py` resolve within: its directory's name parts, or, where its directory gives none, its path, which no name part can spell."""
    return fac_py.scope if fac_py.scope is not None else (fac_py.relative,)


def build_group(declaration: GroupDeclaration) -> Group:
    """Return the group `declaration` names, within the scope of the fac.py that declared it."""
    fac_py = declaration.fac_py
    target = calc_target(fac_py.relative, fac_py.scope, join_name(declaration.parts))
    return Group(
        target,
        declaration.targets,
        _calc_space(fac_py),
        declaration.defaults[-1],
        declaration.location,
        declaration.origin,
    )


def is_assignment(text: str) -> bool:
    """Say whether the command-line argument `text` sets a variable, as Make's `NAME=value` does: its text before its first `=` is a Python identifier."""
    name, separator, _ = text.partition("=")
    return bool(separator) and name.isidentifier()


def is_pattern(name: str) -> bool:
    """Say whether the dotted `name` holds a `*` part, which matches any one name part."""
    return _WILDCARD in name.split(".")


def parse_target(text: str) -> ParsedTarget:
    """Return what `text`, a command-line target for which is_assignment is false, names: a FILE_NAME where it contains `::`, else a PATH where it contains a path separator, else a NAME.

    Raises TargetError for a FILE_NAME naming no fac.py, and for a name holding a character outside name parts, `.`, and `*` standing as a whole part.
    """
    fac_py, separator, rest = text.partition(_FILE_SEPARATOR)
    if separator:
        if not fac_py:
            raise TargetError(f"target {text!r} names no fac.py before {_FILE_SEPARATOR}")
        name, key = _split_key(rest)
        _validate_name(text, name)
        return ParsedTarget(TargetKind.FILE_NAME, fac_py, name, key, text)
    if "/" in text or "\\" in text:
        return ParsedTarget(TargetKind.PATH, None, text, None, text)
    name, key = _split_key(text)
    _validate_name(text, name)
    return ParsedTarget(TargetKind.NAME, None, name, key, text)


def _split_key(text: str) -> tuple[str, str | None]:
    """Return `text` less a trailing `[key]`, and the key, or None where it ends in none."""
    if not text.endswith("]") or "[" not in text:
        return text, None
    name, _, key = text[:-1].rpartition("[")
    return name, key


def _validate_name(text: str, name: str) -> None:
    for part in name.split("."):
        if part == _WILDCARD or is_name_part(part):
            continue
        char = find_invalid_char(part)
        if char is None:
            raise TargetError(
                f"target {text!r} holds an empty name part, though each part of a name holds one or more letters, digits, _, or -"
            )
        raise TargetError(
            f"target {text!r} holds {char!r}, though a name holds only letters, digits, _, -, ., and * as a whole part"
        )


def _split_target(target: str) -> tuple[str, ...]:
    """Return the parts of `target`, as calc_target returns it: the fac.py's path, which no name part can spell, where its directory gives no name part, then each part of the name."""
    fac_py, separator, name = target.partition(_FILE_SEPARATOR)
    if separator:
        return (fac_py, *name.split("."))
    return tuple(target.split("."))


def _matches(pattern: tuple[str, ...], key: tuple[str, ...]) -> bool:
    """Say whether `key` has the parts of `pattern`, each `*` in it standing for one name part."""
    if len(pattern) != len(key):
        return False
    return all(
        wanted == part or (wanted == _WILDCARD and is_name_part(part))
        for wanted, part in zip(pattern, key, strict=True)
    )

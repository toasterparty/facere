"""The decorators and helpers a fac.py calls to define rules and tasks."""

import abc
import copy
import enum
import errno
import glob
import os
import posixpath
import sys
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol, TypeVar, overload

from facere._context import (
    Console,
    Context,
    Declaration,
    FacPy,
    GroupDeclaration,
    Kind,
    Location,
    Pool,
    calc_path_key,
    find_context,
    find_project_path,
    get_context,
    holds_state,
    is_outside_root,
    is_within,
    is_within_any,
    iter_self_and_parents,
    normalize,
)
from facere._diagnostics import Diagnostic, FacereError, Note, find_caller_locations, override
from facere._frozen import Frozen
from facere._hash import UnhashableValueError, calc_value_digest
from facere._match import validate_pattern
from facere._names import TargetError, is_assignment, is_name_part, join_name, parse_target
from facere._version import VERSION

if TYPE_CHECKING:
    import typing_extensions

    # A default, which typing.TypeVar gains only in Python 3.13, makes bare fac.Input mean str.
    _Target = typing_extensions.TypeVar("_Target", default=str)
else:
    _Target = TypeVar("_Target")

_K = TypeVar("_K")
_V = TypeVar("_V")

Input = Annotated[_Target, Kind.INPUT]
"""Annotates a parameter holding a file or directory the rule or task reads, as a path relative to the root. Use `list[fac.Input]` for several, and `fac.Input[fac.Virtual]` for a rule's parameter holding a virtual output another rule writes, or a virtual source."""
OrderOnly = Annotated[str, Kind.ORDER_ONLY]
"""Annotates a rule's parameter holding a file or directory its recipe may read, as a path relative to the root. It is built first, and its path joins the fingerprint, but a change to its content makes the rule stale only once the recipe reports reading it through `fac.add_inputs`. Use `list[fac.OrderOnly]` for several."""
Output = Annotated[_Target, Kind.OUTPUT]
"""Annotates a parameter holding a file or directory the rule writes, as a path relative to the root. Use `list[fac.Output]` for several, and `fac.Output[fac.Virtual]` for a virtual output the recipe sets through `fac.write`."""
Args = Annotated[tuple[str, ...], Kind.ARGS]
"""Annotates a task's parameter holding the arguments after `--` on the command line."""

_F = TypeVar("_F", bound=Callable[..., object])


class Store(Protocol[_K, _V]):
    """What a store class provides, for type checking only, so a store need not subclass it.

    `stamp()` returns a token Facere can hash that changes whenever any virtual output does, or None where the store has none. `read(keys)` returns the virtual outputs among `keys` the store holds, and may return others. `update(changed)` writes the virtual outputs given and leaves the rest as they were. Facere calls one store's methods one at a time, with the root as working directory, and fails the invocation where one changes an attribute of the store.
    """

    def stamp(self) -> object: ...

    def read(self, keys: Collection[_K], /) -> Mapping[_K, _V]: ...

    def update(self, changed: Mapping[_K, _V], /) -> None: ...


class FileStore(abc.ABC):
    """A store kept in the one file at `path`, relative to the root, which identifies it.

    A subclass implements `read()`, returning every virtual output the file holds as a dict from key to value, and `write(outputs)`, replacing the file with exactly the virtual outputs given. Facere never calls `read` while the file is missing, counts a file whose `read` raises before Facere first writes to it as holding nothing, and stamps it by the file's hash, which the hash cache vouches for with one stat. An update reads the file, replaces the virtual outputs that changed, and passes `write` every virtual output, first those the rules declare in definition order, then the rest in the order `read` returned them.
    """

    def __init__(self, path: str) -> None:
        self.path = path

    @abc.abstractmethod
    def read(self) -> Mapping[Any, Any]: ...

    @abc.abstractmethod
    def write(self, outputs: Mapping[Any, Any], /) -> None: ...


class Virtual:
    """One virtual output, `key` in `store`, or a virtual source, `key` whose content `fingerprint(key)` signs. Exactly one of `store=` and `fingerprint=` is given.

    A virtual output is a value, so it goes in `each=` rows, values, and module constants, and two compare equal when their keys are equal and they name the same store object or signature function. A rule declares one with `fac.Output[fac.Virtual]` to write it, or `fac.Input[fac.Virtual]` to read it.
    """

    __slots__ = ("fingerprint", "key", "store")

    def __init__(
        self,
        key: object,
        *,
        store: Store[Any, Any] | FileStore | None = None,
        fingerprint: Callable[[Any], object] | None = None,
    ) -> None:
        if (store is None) == (fingerprint is None):
            raise TypeError("fac.Virtual takes exactly one of store= and fingerprint=")
        self.key = key
        self.store = store
        self.fingerprint = fingerprint

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Virtual):
            return NotImplemented
        return (
            self.key == other.key
            and self.store is other.store
            and self.fingerprint is other.fingerprint
        )

    @override
    def __hash__(self) -> int:
        return hash((self.key, id(self.store), self.fingerprint))

    @override
    def __repr__(self) -> str:
        if self.store is None:
            assert self.fingerprint is not None
            source = f"fingerprint={getattr(self.fingerprint, '__qualname__', self.fingerprint)}"
        else:
            source = f"store={type(self.store).__qualname__}"
        return f"fac.Virtual({self.key!r}, {source})"


class _Out(enum.Enum):
    """The default of a scope's `out=`: a directory named as the scope is."""

    NAME = enum.auto()


class Scope(Frozen):
    """A scope, as `fac.scope` returns it: a value naming a group of rules and tasks and their place in the output directory. A rule or task joins it through a parameter annotated `fac.Scope`, or `fac.Scope | None`, answering to the scope's name followed by its own.

    `parts` holds the scope's name parts, from the outermost scope; `defaults` whether each of those scopes is a default, so its last is this scope's own; and `out_dir` the scope's directory relative to the output directory, or None for the output directory itself. Two scopes are equal when all three are.
    """

    __slots__ = ("defaults", "out_dir", "parts")
    parts: tuple[str, ...]
    out_dir: str | None
    defaults: tuple[bool, ...]

    def __init__(
        self, parts: tuple[str, ...], out_dir: str | None, defaults: tuple[bool, ...]
    ) -> None:
        object.__setattr__(self, "parts", parts)
        object.__setattr__(self, "out_dir", out_dir)
        object.__setattr__(self, "defaults", defaults)

    @override
    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return (self.parts, self.out_dir, self.defaults) == (
            other.parts,
            other.out_dir,
            other.defaults,
        )

    @override
    def __hash__(self) -> int:
        return hash((self.parts, self.out_dir, self.defaults))

    @property
    def is_default(self) -> bool:
        return self.defaults[-1]

    def out(self, path: str = ".", suffix: str | None = None) -> str:
        """Return the mirror of `path` inside the scope's output directory, with its suffix swapped for `suffix` when given, as `fac.out` does for the output directory.

        `fac.scope("release").out("src/a.c", ".o")` is `build/release/src/a.o`. A path already inside the scope's output directory keeps its place, and one elsewhere in the output directory raises ValueError, since another scope's output is written as it is.
        """
        context = get_context("scope.out")
        directory = context.out_dir
        if self.out_dir is not None:
            directory = posixpath.join(directory, self.out_dir)
        relative = normalize(path, context.root)
        if not is_within(relative, directory) and is_within(relative, context.out_dir):
            raise ValueError(
                f"scope '{join_name(self.parts)}' places paths in {directory}, and {relative} lies in the output directory outside it: pass that path directly"
            )
        return _place("scope.out", path, relative, directory, suffix)

    def scope(
        self, name: str, out: str | Literal[_Out.NAME] | None = _Out.NAME, default: bool = False
    ) -> "Scope":
        """Return the scope `name` inside this one, its output directory `out` inside this one's, as `fac.scope` takes them, so `fac.scope("server").scope("release")` places paths in `build/server/release`."""
        return _nest(self, "scope.scope", name, out, default)

    def group(self, name: str, *targets: str, default: bool = False) -> None:
        """Name a group in this scope, as `fac.group` does in the directory scope, so `RELEASE.group("ci", "test", "lint")` answers to `release.ci`. Its targets still resolve relative to the calling fac.py's directory scope."""
        _declare_group(self, "scope.group", name, targets, default)

    @override
    def __repr__(self) -> str:
        return f"fac.scope({join_name(self.parts)!r})"


def scope(
    name: str, out: str | Literal[_Out.NAME] | None = _Out.NAME, default: bool = False
) -> Scope:
    """Return the scope `name`, one name part of letters, digits, `_`, and `-`, whose output directory is `out`, relative to the output directory, as in `RELEASE = fac.scope("release")`.

    `out` defaults to `name`, so `RELEASE.out("src/a.c", ".o")` is `build/release/src/a.o`, and `out=None` keeps the output directory, for a scope that only names, such as one per service gathering its tasks. `default=True` makes the scope a default of the scope holding it. A rule or task whose parameter annotated `fac.Scope` holds the scope is defined in it, under the directory scope of its fac.py, so `fac release.cc` names the rows of `cc` holding `RELEASE`. Raises ValueError for a name that is no name part, and for an `out` that is empty, absolute, or holds `..`.
    """
    return _nest(None, "fac.scope", name, out, default)


def _nest(
    outer: Scope | None,
    caller: str,
    name: str,
    out: str | Literal[_Out.NAME] | None,
    default: bool,
) -> Scope:
    _validate_member(caller, name, default)
    outer_dir = None if outer is None else outer.out_dir
    out_dir = outer_dir
    relative = name if out is _Out.NAME else out
    if relative is not None:
        out_dir = _join_out_dir(caller, outer_dir, relative)
    parts = () if outer is None else outer.parts
    defaults = () if outer is None else outer.defaults
    return Scope((*parts, name), out_dir, (*defaults, default))


def group(name: str, *targets: str, default: bool = False) -> None:
    """Name a group of `targets`, each written as on the command line, in the directory scope of the fac.py calling it, so `fac.group("ci", "test", "lint")` makes `fac ci` build both.

    Each target resolves once collection ends, relative to the calling fac.py's directory scope, so a group may name what any fac.py defines, other groups included, and builds what each target builds, in order, each definition once. `default=True` makes the group a default of the scope holding it. Call it while a fac.py loads. Raises ValueError for a name that is no name part, for no targets, and for a target the command line would reject.
    """
    _declare_group(None, "fac.group", name, targets, default)


def _declare_group(
    outer: Scope | None, caller: str, name: str, targets: tuple[str, ...], default: bool
) -> None:
    context, loading = _get_declaring(caller, "a group")
    _validate_member(caller, name, default)
    if not targets:
        raise ValueError(f"{caller} takes one or more targets to name")
    for target in targets:
        _validate_group_target(caller, target)
    location, origin = find_caller_locations(loading.path)
    parts = () if outer is None else outer.parts
    defaults = () if outer is None else outer.defaults
    context.groups.append(
        GroupDeclaration((*parts, name), (*defaults, default), targets, loading, location, origin)
    )


def _validate_member(caller: str, name: object, default: object) -> None:
    """Raise for `caller` unless `name` is one name part and `default` a bool, as a scope or group takes them."""
    if not isinstance(name, str) or not is_name_part(name):
        raise ValueError(
            f"{caller} takes a name of one or more letters, digits, _, and -, not {name!r}"
        )
    if not isinstance(default, bool):
        raise TypeError(f"{caller} takes default=True or default=False, not {default!r}")


def _get_declaring(caller: str, declared: str) -> tuple[Context, FacPy]:
    """Return the context and the fac.py loading, raising RuntimeError for `caller`, which declares `declared`, while none loads."""
    context = get_context(caller)
    loading = context.loading
    if loading is None:
        raise RuntimeError(
            f"{caller} works only while a fac.py loads, since {declared} made later joins no graph"
        )
    return context, loading


def _validate_group_target(caller: str, target: object) -> None:
    if not isinstance(target, str) or not target:
        raise ValueError(f"{caller} takes each target as a non-empty str, not {target!r}")
    if is_assignment(target):
        raise ValueError(
            f"{caller} takes targets as written on the command line, and {target!r} sets a variable"
        )
    try:
        parse_target(target)
    except TargetError as error:
        raise ValueError(
            f"{caller} takes targets as written on the command line, and {error}"
        ) from None


def _join_out_dir(caller: str, outer_dir: str | None, out: str) -> str | None:
    """Return `out`, validated and normalized, inside `outer_dir`, both relative to the output directory, where None is the output directory itself."""
    if not isinstance(out, str) or not out:
        raise ValueError(f"{caller} takes out= as a relative path, or None, not {out!r}")
    pure = PurePosixPath(out)
    if pure.is_absolute() or os.path.isabs(out) or ".." in pure.parts:
        raise ValueError(f"{caller} takes out= as a path inside the output directory, not {out!r}")
    normalized = posixpath.normpath(out)
    if normalized == ".":
        return outer_dir
    return normalized if outer_dir is None else posixpath.join(outer_dir, normalized)


@overload
def rule(fn: _F, /) -> _F: ...


@overload
def rule(
    *,
    each: Iterable[dict[str, Any]] | None = None,
    name: str | None = None,
    default: bool = False,
    always: bool = False,
    pool: Pool | None = None,
    **values: object,
) -> Callable[[_F], _F]: ...


def rule(
    fn: _F | None = None,
    /,
    *,
    each: Iterable[dict[str, Any]] | None = None,
    name: str | None = None,
    default: bool = False,
    always: bool = False,
    pool: Pool | None = None,
    **values: object,
) -> _F | Callable[[_F], _F]:
    """Define rules from a function, returned unchanged.

    The function's signature declares what each rule reads and writes: a parameter annotated `fac.Input` or `list[fac.Input]` holds the files or directories it reads, one annotated `fac.OrderOnly` or `list[fac.OrderOnly]` those it may read, one annotated `fac.Output` or `list[fac.Output]` files or directories it writes, one annotated `fac.Input[fac.Virtual]` or `fac.Output[fac.Virtual]`, alone or in a list, virtual outputs it reads or writes, the first also virtual sources, one annotated `fac.Scope` the scope it is defined in, which joins no fingerprint, and any other parameter a value. `each=` takes an iterable of dicts, read once here, and defines one rule per dict, each key filling the parameter it names. Keyword arguments fill the parameters they name in every rule, and defaults fill the rest. `name=` replaces the function's name, less one trailing underscore, on the command line, and `default=True` builds the rules when `fac` gets no targets, in place of every rule. `always=True` executes the rules whenever a target reaches them, for what Facere can't see change, such as a program's version, while the rules downstream execute only when an output's content changed. `pool=` takes what `fac.pool` returned, and caps how many of the rules given that pool execute at once.
    """
    rows = None if each is None else tuple(each)
    return _declarator(
        fn,
        is_task=False,
        name=name,
        is_default=default,
        is_always=always,
        pool=pool,
        rows=rows,
        values=values,
    )


@overload
def task(fn: _F, /) -> _F: ...


@overload
def task(
    *,
    each: Iterable[dict[str, Any]] | None = None,
    name: str | None = None,
    default: bool = False,
    **values: object,
) -> Callable[[_F], _F]: ...


def task(
    fn: _F | None = None,
    /,
    *,
    each: Iterable[dict[str, Any]] | None = None,
    name: str | None = None,
    default: bool = False,
    **values: object,
) -> _F | Callable[[_F], _F]:
    """Define tasks from a function, returned unchanged.

    A task takes inputs and values only, and executes whenever a target reaches it, alone, after the rules that output its inputs, with its commands running `fac.Console.LIVE` by default. A parameter annotated `fac.Args` holds the arguments after `--` on the command line when the task is among the targets, else its default, else `()`. `each=`, `name=`, `default=True`, and keyword arguments mean what they mean for `fac.rule`, though no two tasks share a name, so each row of `each=` gives its task a `fac.Scope` of its own.
    """
    rows = None if each is None else tuple(each)
    return _declarator(
        fn,
        is_task=True,
        name=name,
        is_default=default,
        is_always=False,
        pool=None,
        rows=rows,
        values=values,
    )


def out(path: str = ".", suffix: str | None = None) -> str:
    """Return the mirror of `path` inside the output directory, with its suffix swapped for `suffix` when given.

    `fac.out("src/a.c", ".o")` is `build/src/a.o`, and `fac.out()` is the output directory itself. A path already inside the output directory keeps its place.
    """
    context = get_context("fac.out")
    return _place("fac.out", path, normalize(path, context.root), context.out_dir, suffix)


def _place(caller: str, path: str, relative: str, directory: str, suffix: str | None) -> str:
    """Return `relative`, which `path` normalizes to, mirrored inside `directory` unless it lies there already, with its suffix swapped for `suffix` when given."""
    if is_within(relative, directory):
        placed = relative
    elif is_outside_root(relative):
        raise ValueError(f"{caller} takes a path under the root, not {path!r}")
    else:
        placed = posixpath.normpath(posixpath.join(directory, relative))
    if suffix is None:
        return placed
    return PurePosixPath(placed).with_suffix(suffix).as_posix()


def here(path: str = ".") -> str:
    """Return `path`, relative to the directory of the fac.py calling it, as a path relative to the root, so `fac.here("a.c")` in `lib/fac.py` is `lib/a.c`.

    Call it in a fac.py while it loads. Raises RuntimeError anywhere else, since a shared module or a recipe has no directory of its own.
    """
    context = get_context("fac.here")
    loading = context.loading
    if loading is None or sys._getframe(1).f_code.co_filename != loading.path:
        raise RuntimeError(
            "fac.here works only in a fac.py while it loads, since a shared module or a recipe has no directory of its own"
        )
    # Raises for a path that is no str or is empty, which joining would let through.
    normalize(path, context.root)
    return normalize(os.path.join(os.path.dirname(loading.path), path), context.root)


def exclude(*patterns: str) -> None:
    """Keep each directory matching any of `patterns`, and everything in it, out of the walk that finds the fac.py files below the root, as `fac.exclude("vendor", "**/node_modules")` keeps out a vendored project shipping its own fac.py.

    A pattern is relative to the root with `/`, in which `*` matches within one part of a path and `**`, as a whole part, any number of parts, while `?`, `[`, `]`, and `\\` raise ValueError. Call it while the root's fac.py loads, since that file loads first and decides which others load. `fac.sources` still lists the files of an excluded directory.
    """
    context, loading = _get_loading("fac.exclude")
    if loading.path != context.fac_py:
        raise RuntimeError(
            "fac.exclude works only in the root's fac.py, since the root's fac.py loads first and decides which others load"
        )
    context.exclusions.extend([validate_pattern("fac.exclude", pattern) for pattern in patterns])


def pool(size: int) -> Pool:
    """Return a pool that lets `size` of the rules given it execute at once, as in `LINKS = fac.pool(2)` and `@fac.rule(pool=LINKS)`, for rules that are bound by memory or that run workers of their own."""
    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
        raise ValueError(f"fac.pool takes how many rules may execute at once, not {size!r}")
    return Pool(size)


def give_lock() -> None:
    """Let other invocations use the output directory while the calling task goes on, as a server that keeps running does.

    Facere first saves its state and checks that every output this invocation built is still as its rule left it. From then on, another invocation may rebuild a file the task is using. Facere takes the lock again before the targets after the task. A second call does nothing, and a rule's recipe that calls it fails, since recording a rule needs the lock.
    """
    context = get_context("fac.give_lock")
    recipe = context.find_recipe()
    if recipe is None or not recipe.is_task or context.give_lock_cb is None:
        raise RuntimeError(
            "fac.give_lock works only in the recipe of a task, since recording a rule needs the lock"
        )
    context.give_lock_cb()


def add_inputs(paths: Iterable[str]) -> None:
    """Report files the running rule's recipe read, usually what a tool's depfile lists, so a change to any of them makes the rule stale.

    Call it once its tool has run or before reading a file in Python. Each path is relative to the root, or absolute, and any spelling of one counts, such as `src/a/../b.h`. A new file under the root with the name of a reported file makes the rule stale. A file inside the output directory that no rule outputs is scratch, so only its name is kept. A file reported for the first time that changed since the invocation's first rule started executing, or since the rule outputting it finished, leaves the rule stale. Raises IsADirectoryError for a directory, and FileNotFoundError for a kept path that doesn't exist.
    """
    context = get_context("fac.add_inputs")
    recipe = context.get_rule_recipe("fac.add_inputs")
    if isinstance(paths, str):
        raise TypeError(f"fac.add_inputs takes a list of paths, not the string {paths!r}")
    for path in paths:
        relative = normalize(path, context.root)
        key = calc_path_key(relative)
        if is_within_any(key, recipe.tracked):
            continue
        if os.path.isdir(os.path.join(context.root, relative)):
            raise IsADirectoryError(
                errno.EISDIR,
                "fac.add_inputs takes files, and a directory a rule reads is a fac.Input",
                relative,
            )
        recipe.report_name(relative)
        if is_within(relative, context.out_dir) and not is_within_any(key, recipe.output_keys):
            continue
        if not os.path.exists(os.path.join(context.root, relative)):
            raise FileNotFoundError(errno.ENOENT, "fac.add_inputs got a missing file", relative)
        recipe.report(relative)


def write(output: Virtual, value: object) -> None:
    """Set `output`, a virtual output the running rule's recipe declares, to a deep copy of `value`, replacing what an earlier call set, so the recipe may go on changing `value`. Facere writes it to its store once the batch of rules ends.

    Raises TypeError for a value Facere can't hash, and ValueError for a virtual output the rule doesn't declare.
    """
    context = get_context("fac.write")
    recipe = context.get_rule_recipe("fac.write")
    key = recipe.virtual_outputs.get(_validate_virtual("fac.write", output))
    if key is None:
        raise ValueError(
            f"fac.write got {output!r}, which the rule declares as no fac.Output[fac.Virtual]"
        )
    try:
        digest = calc_value_digest(value)
    except UnhashableValueError as error:
        raise TypeError(
            f"fac.write got a value of type {error.type_name}, which Facere can't hash, since {error.reason}"
        ) from None
    recipe.values[key] = (copy.deepcopy(value), digest)


def read(virtual_input: Virtual) -> Any:  # noqa: ANN401 - a fac.Virtual carries no value type
    """Return a deep copy of the value of `virtual_input`, a virtual output the running rule's recipe declares as an input, which the recipe may change: as a rule wrote it earlier in the invocation, as its store returned it earlier, or else as its store's `read` returns it now.

    Raises ValueError for a virtual source, whose content Facere knows only by its signature, and for a virtual output the rule doesn't declare.
    """
    context = get_context("fac.read")
    recipe = context.get_rule_recipe("fac.read")
    if _validate_virtual("fac.read", virtual_input).store is None:
        raise ValueError(
            f"fac.read got the virtual source {virtual_input!r}, whose content Facere knows only by its signature"
        )
    key = recipe.virtual_inputs.get(virtual_input)
    if key is None:
        raise ValueError(
            f"fac.read got {virtual_input!r}, which the rule declares as no fac.Input[fac.Virtual]"
        )
    assert recipe.read_virtual_cb is not None
    return copy.deepcopy(recipe.read_virtual_cb(key))


def _validate_virtual(caller: str, virtual: object) -> Virtual:
    if not isinstance(virtual, Virtual):
        raise TypeError(f"{caller} takes a fac.Virtual, not {virtual!r}")
    return virtual


def read_text(path: str) -> str:
    """Return the text of the UTF-8 file at `path`, relative to the root, with every line ending read as `\\n`."""
    with open(path, encoding="utf-8") as file:
        return file.read()


def write_text(path: str, text: str) -> None:
    """Replace the file at `path`, relative to the root, with `text` in UTF-8, ending lines with `\\n` on every OS so the bytes match across machines."""
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write(text)


def env(**variables: str | None) -> None:
    """Set each variable for every command this invocation runs, or unset it when `None`, and join them all to every rule's fingerprint.

    Call it while a fac.py loads, as in `fac.env(LC_ALL="C", CPATH=None)`. A call in any fac.py sets the variable for the whole project, so calls, in one file or several, may repeat a variable's value but never change it, and `env=` to `fac.run` overrides them for one command.
    """
    context, loading = _get_loading("fac.env")
    settings = context.settings
    location, _ = find_caller_locations(loading.path)
    for name, value in variables.items():
        if value is not None and not isinstance(value, str):
            raise TypeError(
                f"fac.env sets {name} to a string, or unsets it with None, not {value!r}"
            )
        if name in settings.env and settings.env[name] != value:
            raise _build_reset_error(
                "fac.env",
                location,
                f"{name} to {value!r}",
                f"it to {settings.env[name]!r}",
                Note(settings.env_locations[name], f"fac.env sets {name} here"),
            )
    for name, value in variables.items():
        settings.env[name] = value
        settings.env_locations.setdefault(name, location)


def epoch(number: int) -> None:
    """Join `number`, a whole number from 0, to every rule's fingerprint, so raising it executes every rule once, on every machine that builds the commit.

    Call it while the root's fac.py loads, as in `fac.epoch(1)`, and raise it where an edit to code a recipe calls, such as a helper, a class, or a shared module, which no fingerprint holds, changes what rules build. Without a call the epoch is 0. Calls may repeat the number but never change it. Raises RuntimeError in any other fac.py, since the epoch joins every rule's fingerprint.
    """
    context, loading = _get_loading("fac.epoch")
    if loading.path != context.fac_py:
        raise RuntimeError(
            "fac.epoch works only in the root's fac.py, since the epoch joins every rule's fingerprint"
        )
    if isinstance(number, bool) or not isinstance(number, int) or number < 0:
        raise ValueError(f"fac.epoch takes a whole number from 0, not {number!r}")
    settings = context.settings
    location, _ = find_caller_locations(loading.path)
    earlier = settings.epoch_location
    if earlier is not None and settings.epoch != number:
        raise _build_reset_error(
            "fac.epoch",
            location,
            str(number),
            str(settings.epoch),
            Note(earlier, "fac.epoch sets the epoch here"),
        )
    settings.epoch = number
    settings.epoch_location = earlier or location


def console(mode: Console) -> None:
    """Make `mode`, a fac.Console member, the default for the commands of every rule the calling fac.py defines, as in `fac.console(fac.Console.ON_FAILURE)` for a project whose tools print only noise when they succeed.

    Call it while a fac.py loads. An explicit `console=` to `fac.run` overrides it, and a task's commands keep `LIVE`. Calls in one fac.py may repeat the mode but never change it, while each fac.py sets its own.
    """
    context, loading = _get_loading("fac.console")
    if not isinstance(mode, Console):
        raise TypeError(f"fac.console takes a fac.Console member, not {mode!r}")
    settings = context.settings
    location, _ = find_caller_locations(loading.path)
    earlier = settings.console_locations.get(loading.relative)
    current = settings.consoles.get(loading.relative)
    if earlier is not None and current is not None and current is not mode:
        raise _build_reset_error(
            "fac.console",
            location,
            mode.name,
            current.name,
            Note(earlier, "fac.console sets the default here"),
        )
    settings.consoles[loading.relative] = mode
    settings.console_locations[loading.relative] = earlier or location


def sources(*patterns: str) -> list[str]:
    """Return the files under the root that match any of `patterns`, sorted, as paths relative to the root with `/`.

    Each pattern is a glob relative to the root, in which `**` matches any number of directories, as in `fac.sources("src/**/*.c")`. A file or directory whose name starts with `.` matches only a pattern part that starts with `.`, and nothing in the output directory, or in another directory holding Facere's state, matches. Call it while fac.py loads.
    """
    context = _get_loading_context("fac.sources")
    return sorted({path for pattern in patterns for path in _glob(context, pattern)})


def minimum_version(version: str) -> None:
    """Fail collection unless the running Facere is `version` or newer, as in `fac.minimum_version("0.1")`."""
    required = _parse_version(version)
    running = _parse_version(VERSION)
    width = max(len(required), len(running))
    if running + (0,) * (width - len(running)) >= required + (0,) * (width - len(required)):
        return
    shown_required, shown_running = _format_versions(required, running)
    context = find_context()
    loading = context.loading if context else None
    location, _ = find_caller_locations(loading.path if loading else None)
    raise FacereError(
        Diagnostic(
            location,
            f"this project needs Facere {shown_required} or newer. Detected {shown_running}: run `uv tool upgrade facere`",
        )
    )


def _get_loading_context(caller: str) -> Context:
    context = get_context(caller)
    if not context.is_loading:
        raise RuntimeError(
            f"{caller} works only while fac.py loads, since a recipe that calls it reads what no fingerprint holds"
        )
    return context


def _get_loading(caller: str) -> tuple[Context, FacPy]:
    """Return the context and the fac.py loading, raising RuntimeError for `caller` while none loads."""
    context = _get_loading_context(caller)
    assert context.loading is not None, (
        "only a loading fac.py runs the project's code during collection"
    )
    return context, context.loading


def _build_reset_error(
    caller: str, location: Location, setting: str, earlier_setting: str, earlier: Note
) -> FacereError:
    """Return the error for a call of `caller` at `location` setting `setting`, where the call `earlier` notes already set `earlier_setting`."""
    message = f"{caller} sets {setting}, though another call set {earlier_setting}"
    return FacereError(Diagnostic(location, message, (earlier,)))


def _glob(context: Context, pattern: str) -> list[str]:
    if not isinstance(pattern, str) or not pattern:
        raise ValueError(f"fac.sources takes globs relative to the root, not {pattern!r}")
    relative = PurePosixPath(pattern)
    if relative.is_absolute() or os.path.isabs(pattern) or ".." in relative.parts:
        raise ValueError(f"fac.sources takes globs under the root, not {pattern!r}")
    paths = []
    is_state_by_directory: dict[str, bool] = {}
    for match in glob.glob(pattern, root_dir=context.root, recursive=True):
        absolute = os.path.join(context.root, match)
        path = find_project_path(context.root, context.out_dir, absolute)
        if path is None or not os.path.isfile(absolute):
            continue
        if not _is_in_output_directory(context.root, path, is_state_by_directory):
            paths.append(path)
    return paths


def _is_in_output_directory(root: str, path: str, is_state_by_directory: dict[str, bool]) -> bool:
    """Say whether `path` lies in a directory holding Facere's state, as another `--out` leaves one, caching each directory's answer in `is_state_by_directory`."""
    for directory in iter_self_and_parents(posixpath.dirname(path)):
        if directory not in is_state_by_directory:
            is_state_by_directory[directory] = holds_state(os.path.join(root, directory))
        if is_state_by_directory[directory]:
            return True
    return False


def _parse_version(version: str) -> tuple[int, ...]:
    parts = version.split(".")
    if not all(part.isdecimal() for part in parts):
        raise ValueError(f'fac.minimum_version takes a version such as "0.1", not {version!r}')
    return tuple(int(part) for part in parts)


def _format_versions(required: tuple[int, ...], running: tuple[int, ...]) -> tuple[str, str]:
    """Return both versions as major.minor, unless only a later part tells them apart."""
    width = None if required[:2] == running[:2] else 2
    return ".".join(map(str, required[:width])), ".".join(map(str, running[:width]))


def _declarator(
    fn: _F | None,
    *,
    is_task: bool,
    name: str | None,
    is_default: bool,
    is_always: bool,
    pool: object,
    rows: tuple[object, ...] | None,
    values: dict[str, object],
) -> _F | Callable[[_F], _F]:
    def declare(fn: _F) -> _F:
        caller = "@fac.task" if is_task else "@fac.rule"
        context, loading = _get_declaring(caller, "a definition")
        location, origin = find_caller_locations(loading.path)
        context.declarations.append(
            Declaration(
                fac_py=loading,
                is_task=is_task,
                fn=fn,
                name=name,
                is_default=is_default,
                is_always=is_always,
                pool=pool,
                rows=rows,
                values=values,
                location=location,
                origin=origin,
            )
        )
        return fn

    return declare if fn is None else declare(fn)

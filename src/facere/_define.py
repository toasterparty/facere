"""Defining rules and tasks: each @fac.rule or @fac.task declaration's parameters classified by annotation and filled, one definition per each= row."""

from __future__ import annotations

import enum
import inspect
import os
import re
import types
import typing
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from facere._api import Args, Virtual
from facere._context import FAC_PY_NAME, Context, Declaration, Kind, Location, Pool, normalize
from facere._diagnostics import Diagnostic, Note
from facere._version import VERSION
from facere._virtuals import Stores, VirtualError

_RESERVED_OPTIONS = ("each", "name", "default", "pool", "always", "clear")
# A URI scheme of two characters or more, so a Windows drive letter is none.
_URI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+://")
_PATH_ANNOTATIONS = {
    Kind.INPUT: "fac.Input",
    Kind.ORDER_ONLY: "fac.OrderOnly",
    Kind.OUTPUT: "fac.Output",
}


class _Slot(enum.Enum):
    VALUE = enum.auto()
    TEXT = enum.auto()
    ARGS = enum.auto()


class _PathSlot(NamedTuple):
    """A parameter holding paths, or where `is_virtual`, fac.Virtual values."""

    kind: Kind
    is_list: bool
    is_virtual: bool = False

    @property
    def annotation(self) -> str:
        name = _PATH_ANNOTATIONS[self.kind]
        if self.is_virtual:
            name = f"{name}[fac.Virtual]"
        return f"list[{name}]" if self.is_list else name


class _Declared(typing.Protocol):
    @property
    def location(self) -> Location: ...

    @property
    def origin(self) -> Location: ...


def diagnose(subject: _Declared, message: str, notes: tuple[Note, ...] = ()) -> Diagnostic:
    """Return an error at `subject`'s line in the root's fac.py, noting the decorator's own line when a module declared it."""
    if subject.origin != subject.location:
        notes = (Note(subject.origin, "declared here"), *notes)
    return Diagnostic(subject.location, message, notes)


@dataclass(frozen=True, slots=True, eq=False)
class Definition:
    """A rule, or a task when `is_task`, with every parameter filled.

    `args_slot` places a task's fac.Args parameter: an index into `args`, a key of `kwargs`, or None when it has none. `path_values` holds the paths of each fac.Input, fac.OrderOnly, and fac.Output parameter, and the engine key of each fac.Virtual. `virtual_inputs` and `virtual_outputs` map the engine key of each virtual output the rule reads and writes to its fac.Virtual, `virtual_sources` that of each virtual source it inputs, and `shown_outputs` holds its outputs as messages show them, the paths first.
    """

    is_task: bool
    name: str
    location: Location
    origin: Location
    is_default: bool
    is_always: bool
    pool: Pool | None
    fn: Callable[..., object]
    args: tuple[object, ...]
    kwargs: dict[str, object]
    inputs: tuple[str, ...]
    order_only: tuple[str, ...]
    outputs: tuple[str, ...]
    values: dict[str, object]
    text_values: dict[str, object]
    path_values: dict[str, object]
    args_slot: int | str | None
    virtual_inputs: dict[str, Virtual]
    virtual_outputs: dict[str, Virtual]
    virtual_sources: dict[str, Virtual]
    shown_outputs: tuple[str, ...]

    @property
    def prerequisites(self) -> tuple[str, ...]:
        """Return the paths that must be built before this definition executes."""
        return (*self.inputs, *self.order_only)

    @property
    def keys(self) -> tuple[str, ...]:
        """Return the engine key of every output, the paths first, which the rule's record is keyed by."""
        return (*self.outputs, *self.virtual_outputs)

    @property
    def label(self) -> str:
        if self.is_task:
            return f"task '{self.name}'"
        return f"rule '{self.name}' ({self.shown_outputs[0]})"

    def calc_call(
        self, task_args: tuple[str, ...] | None
    ) -> tuple[tuple[object, ...], dict[str, object]]:
        """Return the arguments to call the recipe with, `task_args` filling its fac.Args parameter unless None."""
        if task_args is None or self.args_slot is None:
            return self.args, self.kwargs
        if isinstance(self.args_slot, str):
            return self.args, {**self.kwargs, self.args_slot: task_args}
        args = list(self.args)
        args[self.args_slot] = task_args
        return tuple(args), self.kwargs


def define_all(
    context: Context,
    module_globals: dict[str, object],
    stores: Stores,
    errors: list[Diagnostic],
) -> Iterable[Definition]:
    """Yield the definitions each declaration loading the root's fac.py made, whose module holds `module_globals`, adding each fac.Virtual they name to `stores`. A declaration with problems yields none, adding them to `errors`."""
    for declaration in context.declarations:
        problems: list[str] = []
        definitions = _define(context, declaration, module_globals, stores, problems)
        errors.extend(diagnose(declaration, problem) for problem in dict.fromkeys(problems))
        if not problems:
            yield from definitions


def _define(
    context: Context,
    declaration: Declaration,
    module_globals: dict[str, object],
    stores: Stores,
    problems: list[str],
) -> list[Definition]:
    decorator = "fac.task" if declaration.is_task else "fac.rule"
    fn = declaration.fn
    if not isinstance(fn, types.FunctionType):
        problems.append(f"@{decorator} takes a function defined with def, not {type(fn).__name__}")
        return []
    if _is_foreign_fac_py(context, fn.__code__.co_filename):
        problems.append(
            "this definition comes from another project's fac.py, which a module imported"
        )
        return []
    if fn.__code__.co_filename == context.fac_py and fn.__globals__ is not module_globals:
        problems.append("fac.py ran a second time because a module imported it")
        return []
    signature = inspect.signature(fn)
    name = _calc_name(fn, declaration, problems)
    slots = _classify_parameters(fn, signature, decorator, problems)
    for key in declaration.values:
        if key in _RESERVED_OPTIONS:
            problems.append(f"{decorator} takes no {key}= option in Facere {VERSION}")
        elif key not in signature.parameters:
            problems.append(f"{decorator}({key}=...) names no parameter of {fn.__name__}")
    if declaration.pool is not None and not isinstance(declaration.pool, Pool):
        problems.append(f"pool= takes what fac.pool returned, not {declaration.pool!r}")
    if problems:
        return []
    definitions = []
    rows = declaration.rows if declaration.rows is not None else ({},)
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            problems.append(f"each= item {index} is a {type(row).__name__}, not a dict")
            continue
        bound = _bind(signature, slots, row, index, declaration.values, problems)
        if bound is None:
            continue
        definition = _build_definition(
            context, declaration, name, signature, slots, bound, stores, problems
        )
        if definition is not None:
            definitions.append(definition)
    return definitions


def _is_foreign_fac_py(context: Context, path: str) -> bool:
    if os.path.basename(path) != FAC_PY_NAME:
        return False
    return os.path.normcase(os.path.abspath(path)) != os.path.normcase(context.fac_py)


def _calc_name(fn: types.FunctionType, declaration: Declaration, problems: list[str]) -> str:
    name = fn.__name__.removesuffix("_") if declaration.name is None else declaration.name
    if not isinstance(name, str) or not name or "/" in name or "\\" in name or name.startswith("-"):
        problems.append(f"the name {name!r} can't be typed as a target")
    return str(name)


def _classify_parameters(
    fn: types.FunctionType, signature: inspect.Signature, decorator: str, problems: list[str]
) -> dict[str, _Slot | _PathSlot]:
    try:
        hints = typing.get_type_hints(fn, include_extras=True)
    except Exception as error:  # noqa: BLE001 - evaluating an annotation runs arbitrary code
        problems.append(
            f"can't read the annotations of {fn.__name__}: {type(error).__name__}: {error}"
        )
        return {}
    slots = {}
    for parameter in signature.parameters.values():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            star = "*" if parameter.kind is parameter.VAR_POSITIONAL else "**"
            problems.append(
                f"{fn.__name__} takes {star}{parameter.name}, which no rule or task can fill"
            )
            continue
        if parameter.name in _RESERVED_OPTIONS:
            problems.append(
                f"parameter {parameter.name} is named after a {decorator} option, so no keyword argument can fill it"
            )
            continue
        slot = _classify(hints.get(parameter.name, inspect.Parameter.empty))
        if slot is None:
            problems.append(
                f"parameter {parameter.name} has an annotation Facere can't read, and reads only fac.Input, fac.OrderOnly, fac.Output, fac.Input[fac.Virtual], and fac.Output[fac.Virtual], each alone or in a list, and fac.Args"
            )
            continue
        slots[parameter.name] = slot
    return slots


def _classify(hint: object) -> _Slot | _PathSlot | None:
    if hint == Args:
        return _Slot.ARGS
    if hint is str:
        return _Slot.TEXT
    slot = _find_path_slot(hint, is_list=False)
    if slot is not None:
        return slot
    args = typing.get_args(hint)
    if typing.get_origin(hint) is list and len(args) == 1:
        slot = _find_path_slot(args[0], is_list=True)
        if slot is not None:
            return slot
        if args[0] is str:
            return _Slot.TEXT
    return None if _mentions_kind(hint) else _Slot.VALUE


def _find_path_slot(hint: object, *, is_list: bool) -> _PathSlot | None:
    """Return the slot of a fac.Input, fac.OrderOnly, or fac.Output annotation, whose bare form subscripts nothing, so its base is a TypeVar meaning str."""
    if typing.get_origin(hint) is not typing.Annotated:
        return None
    base, *metadata = typing.get_args(hint)
    kinds = [item for item in metadata if isinstance(item, Kind)]
    if len(kinds) != 1 or kinds[0] is Kind.ARGS:
        return None
    (kind,) = kinds
    if base is str or isinstance(base, typing.TypeVar):
        return _PathSlot(kind, is_list)
    if base is Virtual and kind is not Kind.ORDER_ONLY:
        return _PathSlot(kind, is_list, is_virtual=True)
    return None


def _mentions_kind(hint: object) -> bool:
    if isinstance(hint, Kind):
        return True
    return any(_mentions_kind(arg) for arg in typing.get_args(hint))


def _bind(
    signature: inspect.Signature,
    slots: dict[str, _Slot | _PathSlot],
    row: Mapping[typing.Any, object],
    index: int,
    values: dict[str, object],
    problems: list[str],
) -> dict[str, object] | None:
    unknown = [
        f"each= item {index} fills {key!r}, which names no parameter"
        for key in row
        if key not in signature.parameters
    ]
    conflicts = [
        f"parameter {key} gets a value from both each= and keyword argument {key}="
        for key in values
        if key in row
    ]
    bound = {**row, **values}
    filled_args = [
        f"parameter {name} is annotated fac.Args, so only the command line fills it"
        for name, slot in slots.items()
        if slot is _Slot.ARGS and name in bound
    ]
    for name, slot in slots.items():
        if slot is _Slot.ARGS and signature.parameters[name].default is inspect.Parameter.empty:
            bound.setdefault(name, ())
    missing = [
        f"parameter {p.name} has no value"
        for p in signature.parameters.values()
        if p.name not in bound and p.default is p.empty
    ]
    problems.extend([*unknown, *conflicts, *filled_args, *missing])
    if unknown or conflicts or filled_args or missing:
        return None
    return {p.name: bound.get(p.name, p.default) for p in signature.parameters.values()}


def _build_definition(
    context: Context,
    declaration: Declaration,
    name: str,
    signature: inspect.Signature,
    slots: dict[str, _Slot | _PathSlot],
    bound: dict[str, object],
    stores: Stores,
    problems: list[str],
) -> Definition | None:
    paths_by_kind: dict[Kind, list[str]] = {kind: [] for kind in _PATH_ANNOTATIONS}
    virtuals_by_kind: dict[Kind, dict[str, Virtual]] = {Kind.INPUT: {}, Kind.OUTPUT: {}}
    virtual_sources: dict[str, Virtual] = {}
    filled: dict[str, object] = {}
    values: dict[str, object] = {}
    text_values: dict[str, object] = {}
    path_values: dict[str, object] = {}
    args_parameters = []
    are_paths_valid = True
    for parameter, slot in slots.items():
        value = bound[parameter]
        if slot is _Slot.ARGS:
            args_parameters.append(parameter)
        elif isinstance(slot, _PathSlot) and slot.is_virtual:
            keyed = _key_virtuals(stores, parameter, slot, value, problems)
            if keyed is None:
                are_paths_valid = False
                continue
            for key, virtual in keyed:
                held = virtual_sources if virtual.store is None else virtuals_by_kind[slot.kind]
                held[key] = virtual
            keys = [key for key, _ in keyed]
            path_values[parameter] = keys if slot.is_list else keys[0]
            value = [virtual for _, virtual in keyed] if slot.is_list else value
        elif isinstance(slot, _PathSlot):
            paths = _normalize_paths(context, parameter, slot, value, problems)
            if paths is None:
                are_paths_valid = False
                continue
            paths_by_kind[slot.kind].extend(paths)
            value = path_values[parameter] = paths if slot.is_list else paths[0]
        elif slot is _Slot.TEXT:
            text_values[parameter] = value
        else:
            values[parameter] = value
        filled[parameter] = value
    outputs = paths_by_kind[Kind.OUTPUT]
    virtual_inputs = virtuals_by_kind[Kind.INPUT]
    virtual_outputs = virtuals_by_kind[Kind.OUTPUT]
    if declaration.is_task and paths_by_kind[Kind.ORDER_ONLY]:
        problems.append(
            f"task {name} declares a fac.OrderOnly input, which only a rule's record can use, since a task records nothing"
        )
    if declaration.is_task and (virtual_inputs or virtual_sources):
        problems.append(
            f"task {name} declares a fac.Input[fac.Virtual], which only a rule's record can track, since a task records nothing"
        )
    if declaration.is_task and (outputs or virtual_outputs):
        problems.append(f"task {name} declares an output, but a task writes no tracked output")
    if not declaration.is_task and not (outputs or virtual_outputs) and are_paths_valid:
        problems.append(f"rule {name} declares no output")
    if args_parameters and not declaration.is_task:
        problems.append(
            f"rule {name} takes {args_parameters[0]}, annotated fac.Args, but only a task receives the command line's arguments"
        )
    if len(args_parameters) > 1:
        problems.append(
            f"task {name} takes {len(args_parameters)} parameters annotated fac.Args, though only one receives the arguments after --"
        )
    if problems:
        return None
    positional = [p.name for p in signature.parameters.values() if p.kind is not p.KEYWORD_ONLY]
    args = tuple(filled[parameter] for parameter in positional)
    kwargs = {
        p.name: filled[p.name] for p in signature.parameters.values() if p.kind is p.KEYWORD_ONLY
    }
    args_slot = None
    if args_parameters:
        (parameter,) = args_parameters
        args_slot = positional.index(parameter) if parameter in positional else parameter
    return Definition(
        is_task=declaration.is_task,
        name=name,
        location=declaration.location,
        origin=declaration.origin,
        is_default=declaration.is_default,
        is_always=declaration.is_always,
        pool=declaration.pool if isinstance(declaration.pool, Pool) else None,
        fn=declaration.fn,
        args=args,
        kwargs=kwargs,
        inputs=tuple(paths_by_kind[Kind.INPUT]),
        order_only=tuple(paths_by_kind[Kind.ORDER_ONLY]),
        outputs=tuple(outputs),
        values=values,
        text_values=text_values,
        path_values=path_values,
        args_slot=args_slot,
        virtual_inputs=virtual_inputs,
        virtual_outputs=virtual_outputs,
        virtual_sources=virtual_sources,
        shown_outputs=(
            *outputs,
            *(stores.show(key, name) for key in virtual_outputs),
        ),
    )


def _normalize_paths(
    context: Context, parameter: str, slot: _PathSlot, value: object, problems: list[str]
) -> list[str] | None:
    items = value if slot.is_list else [value]
    if isinstance(items, list | tuple):
        paths = [item for item in items if isinstance(item, str) and item]
        uri = next((path for path in paths if _URI.match(path)), None)
        if uri is not None and slot.kind is Kind.INPUT:
            problems.append(
                f"parameter {parameter} is annotated {slot.annotation} but holds the URI {uri!r}, not a path, and an input that is no file is a fac.Virtual"
            )
            return None
        if len(paths) == len(items):
            return [normalize(path, context.root) for path in paths]
    expected = "a list of paths" if slot.is_list else "a path"
    problems.append(
        f"parameter {parameter} is annotated {slot.annotation} but holds {value!r}, not {expected}"
    )
    return None


def _key_virtuals(
    stores: Stores, parameter: str, slot: _PathSlot, value: object, problems: list[str]
) -> list[tuple[str, Virtual]] | None:
    """Return the engine key of each virtual output or virtual source a fac.Input[fac.Virtual] or fac.Output[fac.Virtual] parameter holds, with its fac.Virtual, or None where it holds anything else."""
    items = value if slot.is_list else [value]
    if not isinstance(items, list | tuple) or not all(isinstance(item, Virtual) for item in items):
        expected = "a list of fac.Virtual values" if slot.is_list else "a fac.Virtual"
        problems.append(
            f"parameter {parameter} is annotated {slot.annotation} but holds {value!r}, not {expected}"
        )
        return None
    keyed = []
    for virtual in items:
        assert isinstance(virtual, Virtual)
        if virtual.store is None and slot.kind is Kind.OUTPUT:
            problems.append(
                f"parameter {parameter} is annotated {slot.annotation} but holds the virtual source {virtual!r}, which no rule writes, since Facere knows it only by its signature"
            )
            return None
        try:
            keyed.append((stores.add(virtual), virtual))
        except VirtualError as error:
            problems.append(f"parameter {parameter} holds {error}")
            return None
    return keyed

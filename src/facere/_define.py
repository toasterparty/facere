"""Defining rules and tasks: each @fac.rule or @fac.task declaration's parameters classified by annotation and filled, one definition per each= row."""

from __future__ import annotations

import enum
import inspect
import os
import re
import types
import typing
from collections.abc import Callable, Iterable, Mapping
from typing import NamedTuple

from facere._api import Args, Scope, Virtual
from facere._context import FAC_PY_NAME, Context, Declaration, Kind, Location, Pool, normalize
from facere._diagnostics import Diagnostic, Note
from facere._frozen import Frozen
from facere._names import calc_target, find_invalid_char, join_name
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
    SCOPE = enum.auto()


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


class _Parameters(NamedTuple):
    """A recipe's parameters, read from its signature once for every each= row: each one's default by name in order, `inspect.Parameter.empty` where it has none, then the names of those passed by position and of those passed by keyword only."""

    defaults: dict[str, object]
    positional: tuple[str, ...]
    keyword_only: tuple[str, ...]


def _calc_parameters(signature: inspect.Signature) -> _Parameters:
    parameters = signature.parameters.values()
    return _Parameters(
        {p.name: p.default for p in parameters},
        tuple(p.name for p in parameters if p.kind is not p.KEYWORD_ONLY),
        tuple(p.name for p in parameters if p.kind is p.KEYWORD_ONLY),
    )


class _Declared(typing.Protocol):
    @property
    def location(self) -> Location: ...

    @property
    def origin(self) -> Location: ...


def diagnose(subject: _Declared, message: str, notes: tuple[Note, ...] = ()) -> Diagnostic:
    """Return an error at `subject`'s line in the fac.py that declared it, noting the decorator's own line when a module declared it."""
    if subject.origin != subject.location:
        notes = (Note(subject.origin, "declared here"), *notes)
    return Diagnostic(subject.location, message, notes)


class Definition(Frozen):
    """A rule, or a task when `is_task`, with every parameter filled.

    `fac_py` is the defining fac.py relative to the root, `scope` the fac.Scope its parameter annotated so holds, `file_name` the name within that file, which the scope's parts prefix, and `name` the full dotted name, or None where the fac.py lies in a directory that gives no name part. `args_slot` places a task's fac.Args parameter: an index into `args`, a key of `kwargs`, or None when it has none. `path_values` holds the paths of each fac.Input, fac.OrderOnly, and fac.Output parameter, and the engine key of each fac.Virtual. `virtual_inputs` and `virtual_outputs` map the engine key of each virtual output the rule reads and writes to its fac.Virtual, `virtual_sources` that of each virtual source it inputs, and `shown_outputs` holds its outputs as messages show them, the paths first.
    """

    __slots__ = (
        "args",
        "args_slot",
        "fac_py",
        "file_name",
        "fn",
        "inputs",
        "is_always",
        "is_default",
        "is_task",
        "kwargs",
        "location",
        "name",
        "order_only",
        "origin",
        "outputs",
        "path_values",
        "pool",
        "scope",
        "shown_outputs",
        "text_values",
        "values",
        "virtual_inputs",
        "virtual_outputs",
        "virtual_sources",
    )
    is_task: bool
    fac_py: str
    scope: Scope | None
    file_name: str
    name: str | None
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

    def __init__(
        self,
        is_task: bool,
        fac_py: str,
        scope: Scope | None,
        file_name: str,
        name: str | None,
        location: Location,
        origin: Location,
        is_default: bool,
        is_always: bool,
        pool: Pool | None,
        fn: Callable[..., object],
        args: tuple[object, ...],
        kwargs: dict[str, object],
        inputs: tuple[str, ...],
        order_only: tuple[str, ...],
        outputs: tuple[str, ...],
        values: dict[str, object],
        text_values: dict[str, object],
        path_values: dict[str, object],
        args_slot: int | str | None,
        virtual_inputs: dict[str, Virtual],
        virtual_outputs: dict[str, Virtual],
        virtual_sources: dict[str, Virtual],
        shown_outputs: tuple[str, ...],
    ) -> None:
        object.__setattr__(self, "is_task", is_task)
        object.__setattr__(self, "fac_py", fac_py)
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "file_name", file_name)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "location", location)
        object.__setattr__(self, "origin", origin)
        object.__setattr__(self, "is_default", is_default)
        object.__setattr__(self, "is_always", is_always)
        object.__setattr__(self, "pool", pool)
        object.__setattr__(self, "fn", fn)
        object.__setattr__(self, "args", args)
        object.__setattr__(self, "kwargs", kwargs)
        object.__setattr__(self, "inputs", inputs)
        object.__setattr__(self, "order_only", order_only)
        object.__setattr__(self, "outputs", outputs)
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "text_values", text_values)
        object.__setattr__(self, "path_values", path_values)
        object.__setattr__(self, "args_slot", args_slot)
        object.__setattr__(self, "virtual_inputs", virtual_inputs)
        object.__setattr__(self, "virtual_outputs", virtual_outputs)
        object.__setattr__(self, "virtual_sources", virtual_sources)
        object.__setattr__(self, "shown_outputs", shown_outputs)

    @property
    def prerequisites(self) -> tuple[str, ...]:
        """Return the paths that must be built before this definition executes."""
        return (*self.inputs, *self.order_only)

    @property
    def keys(self) -> tuple[str, ...]:
        """Return the engine key of every output, the paths first, which the rule's record is keyed by."""
        return (*self.outputs, *self.virtual_outputs)

    @property
    def target(self) -> str:
        """Return what names this definition alone: its dotted name, else its fac.py and its name within that file, as `my.lib/fac.py::x`."""
        return (
            self.name if self.name is not None else calc_target(self.fac_py, None, self.file_name)
        )

    @property
    def label(self) -> str:
        if self.is_task:
            return f"task '{self.target}'"
        return f"rule '{self.target}' ({self.shown_outputs[0]})"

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
    module_globals: dict[str, dict[str, object]],
    stores: Stores,
    errors: list[Diagnostic],
    empty_names: set[str],
) -> Iterable[Definition]:
    """Yield the definitions each declaration loading the fac.py files made, whose modules hold `module_globals` by absolute path, adding each fac.Virtual they name to `stores`. A declaration with problems yields none, adding them to `errors`. A declaration whose each= is empty yields none too, adding its dotted name, where it has one, to `empty_names`."""
    globals_by_path = {
        os.path.normcase(path): namespace for path, namespace in module_globals.items()
    }
    for declaration in context.declarations:
        problems: list[str] = []
        definitions = _define(context, declaration, globals_by_path, stores, problems, empty_names)
        errors.extend(diagnose(declaration, problem) for problem in dict.fromkeys(problems))
        if not problems:
            yield from definitions


def _define(
    context: Context,
    declaration: Declaration,
    globals_by_path: dict[str, dict[str, object]],
    stores: Stores,
    problems: list[str],
    empty_names: set[str],
) -> list[Definition]:
    decorator = "fac.task" if declaration.is_task else "fac.rule"
    fn = declaration.fn
    if not isinstance(fn, types.FunctionType):
        problems.append(f"@{decorator} takes a function defined with def, not {type(fn).__name__}")
        return []
    path = fn.__code__.co_filename
    key = os.path.normcase(os.path.abspath(path))
    if os.path.basename(path) == FAC_PY_NAME and key not in globals_by_path:
        problems.append(
            "this definition comes from another project's fac.py, which a module imported"
        )
        return []
    if key in globals_by_path and fn.__globals__ is not globals_by_path[key]:
        shown = normalize(path, context.root)
        problems.append(
            f"{shown} ran a second time because a module imported it: move what modules share into a shared module, such as tools/build.py"
        )
        return []
    signature = inspect.signature(fn)
    local_name = _calc_name(fn, declaration, problems)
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
    directory_scope = declaration.fac_py.scope
    if not rows and directory_scope is not None:
        empty_names.add(join_name((*directory_scope, local_name)))
    parameters = _calc_parameters(signature)
    scope_parameter = next((name for name, slot in slots.items() if slot is _Slot.SCOPE), None)
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            problems.append(f"each= item {index} is a {type(row).__name__}, not a dict")
            continue
        bound = _bind(parameters, slots, row, index, declaration.values, problems)
        if bound is None:
            continue
        definition = _build_definition(
            context,
            declaration,
            local_name,
            parameters,
            slots,
            scope_parameter,
            bound,
            stores,
            problems,
        )
        if definition is not None:
            definitions.append(definition)
    return definitions


def _calc_name(fn: types.FunctionType, declaration: Declaration, problems: list[str]) -> str:
    """Return the name of a declaration within its fac.py, one name part, adding a problem where it is none."""
    name = fn.__name__.removesuffix("_") if declaration.name is None else declaration.name
    if not isinstance(name, str):
        problems.append(f"name= takes a string, not {name!r}")
        return repr(name)
    if not name:
        problems.append(
            "the name '' is empty, though a name part holds one or more letters, digits, _, or -"
        )
        return name
    invalid = find_invalid_char(name)
    if invalid is not None:
        problems.append(
            f"the name {name!r} holds {invalid!r}, though a name part holds only letters, digits, _, and -"
        )
    return name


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
    scope_count = sum(slot is _Slot.SCOPE for slot in slots.values())
    if scope_count > 1:
        problems.append(
            f"{fn.__name__} takes {scope_count} parameters annotated fac.Scope, though a rule or task has one scope"
        )
    return slots


def _classify(hint: object) -> _Slot | _PathSlot | None:
    if hint == Args:
        return _Slot.ARGS
    if hint is str:
        return _Slot.TEXT
    if hint is Scope or _is_optional_scope(hint):
        return _Slot.SCOPE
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


def _is_optional_scope(hint: object) -> bool:
    """Say whether `hint` is `fac.Scope | None`, spelled with `|` or with typing.Optional."""
    is_union = typing.get_origin(hint) in (typing.Union, types.UnionType)
    return is_union and set(typing.get_args(hint)) == {Scope, type(None)}


def _mentions_kind(hint: object) -> bool:
    if isinstance(hint, Kind):
        return True
    return any(_mentions_kind(arg) for arg in typing.get_args(hint))


def _bind(
    parameters: _Parameters,
    slots: dict[str, _Slot | _PathSlot],
    row: Mapping[typing.Any, object],
    index: int,
    values: dict[str, object],
    problems: list[str],
) -> dict[str, object] | None:
    defaults = parameters.defaults
    empty = inspect.Parameter.empty
    unknown = [
        f"each= item {index} fills {key!r}, which names no parameter"
        for key in row
        if key not in defaults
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
        if slot is _Slot.ARGS and defaults[name] is empty:
            bound.setdefault(name, ())
    missing = [
        f"parameter {name} has no value"
        for name, default in defaults.items()
        if name not in bound and default is empty
    ]
    problems.extend([*unknown, *conflicts, *filled_args, *missing])
    if unknown or conflicts or filled_args or missing:
        return None
    return {name: bound.get(name, default) for name, default in defaults.items()}


def _build_definition(
    context: Context,
    declaration: Declaration,
    local_name: str,
    parameters: _Parameters,
    slots: dict[str, _Slot | _PathSlot],
    scope_parameter: str | None,
    bound: dict[str, object],
    stores: Stores,
    problems: list[str],
) -> Definition | None:
    """Return the definition of one each= row, whose arguments `bound` holds, or None, adding its problems to `problems`. `scope_parameter` names the parameter annotated fac.Scope, if any."""
    scope = None
    if scope_parameter is not None:
        scope = _find_scope(scope_parameter, bound[scope_parameter], problems)
    file_name = local_name if scope is None else join_name((*scope.parts, local_name))
    directory_scope = declaration.fac_py.scope
    target = calc_target(declaration.fac_py.relative, directory_scope, file_name)
    name = None if directory_scope is None else target
    # Lists and dicts of their own, not dicts keyed by Kind, whose hash is a Python call.
    inputs: list[str] = []
    order_only: list[str] = []
    outputs: list[str] = []
    virtual_inputs: dict[str, Virtual] = {}
    virtual_outputs: dict[str, Virtual] = {}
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
            stored = virtual_inputs if slot.kind is Kind.INPUT else virtual_outputs
            for key, virtual in keyed:
                held = virtual_sources if virtual.store is None else stored
                held[key] = virtual
            keys = [key for key, _ in keyed]
            path_values[parameter] = keys if slot.is_list else keys[0]
            value = [virtual for _, virtual in keyed] if slot.is_list else value
        elif isinstance(slot, _PathSlot):
            paths = _normalize_paths(context, parameter, slot, value, problems)
            if paths is None:
                are_paths_valid = False
                continue
            if slot.kind is Kind.INPUT:
                inputs.extend(paths)
            elif slot.kind is Kind.OUTPUT:
                outputs.extend(paths)
            else:
                order_only.extend(paths)
            value = path_values[parameter] = paths if slot.is_list else paths[0]
        elif slot is _Slot.TEXT:
            text_values[parameter] = value
        elif slot is _Slot.VALUE:
            values[parameter] = value
        filled[parameter] = value
    if declaration.is_task and order_only:
        problems.append(
            f"task {target} declares a fac.OrderOnly input, which only a rule's record can use, since a task records nothing"
        )
    if declaration.is_task and (virtual_inputs or virtual_sources):
        problems.append(
            f"task {target} declares a fac.Input[fac.Virtual], which only a rule's record can track, since a task records nothing"
        )
    if declaration.is_task and (outputs or virtual_outputs):
        problems.append(f"task {target} declares an output, but a task writes no tracked output")
    if not declaration.is_task and not (outputs or virtual_outputs) and are_paths_valid:
        problems.append(f"rule {target} declares no output")
    if args_parameters and not declaration.is_task:
        problems.append(
            f"rule {target} takes {args_parameters[0]}, annotated fac.Args, but only a task receives the command line's arguments"
        )
    if len(args_parameters) > 1:
        problems.append(
            f"task {target} takes {len(args_parameters)} parameters annotated fac.Args, though only one receives the arguments after --"
        )
    if problems:
        return None
    positional = parameters.positional
    args = tuple([filled[parameter] for parameter in positional])
    kwargs = {parameter: filled[parameter] for parameter in parameters.keyword_only}
    args_slot = None
    if args_parameters:
        (parameter,) = args_parameters
        args_slot = positional.index(parameter) if parameter in positional else parameter
    return Definition(
        is_task=declaration.is_task,
        fac_py=declaration.fac_py.relative,
        scope=scope,
        file_name=file_name,
        name=name,
        location=declaration.location,
        origin=declaration.origin,
        is_default=declaration.is_default,
        is_always=declaration.is_always,
        pool=declaration.pool if isinstance(declaration.pool, Pool) else None,
        fn=declaration.fn,
        args=args,
        kwargs=kwargs,
        inputs=tuple(inputs),
        order_only=tuple(order_only),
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
            *(stores.show(key, target) for key in virtual_outputs),
        ),
    )


def _find_scope(parameter: str, value: object, problems: list[str]) -> Scope | None:
    """Return `value`, which a row gives `parameter`, annotated fac.Scope, where it is a fac.Scope, or None where it is None, adding a problem where it is anything else."""
    if value is None or isinstance(value, Scope):
        return value
    problems.append(
        f"parameter {parameter} is annotated fac.Scope but holds {value!r}, not a fac.Scope or None"
    )
    return None


def _normalize_paths(
    context: Context, parameter: str, slot: _PathSlot, value: object, problems: list[str]
) -> list[str] | None:
    items = value if slot.is_list else [value]
    if isinstance(items, list | tuple):
        paths = [item for item in items if isinstance(item, str) and item]
        is_input = slot.kind is Kind.INPUT
        uri = next((path for path in paths if _URI.match(path)), None) if is_input else None
        if uri is not None:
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
    items = value if slot.is_list else (value,)
    if not isinstance(items, list | tuple) or not all(
        [isinstance(item, Virtual) for item in items]
    ):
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

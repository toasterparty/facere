"""The targets of an invocation, and of each group: which definitions each names, and how they split into batches of rules, each ended by a task."""

from __future__ import annotations

import enum
import os
import shlex
from collections.abc import Iterable, Iterator, Sequence
from typing import TYPE_CHECKING, NamedTuple

from facere._context import normalize
from facere._define import Definition, diagnose
from facere._diagnostics import Diagnostic, FacereError, Note
from facere._names import (
    Group,
    TargetError,
    TargetKind,
    is_assignment,
    is_pattern,
    parse_target,
)

if TYPE_CHECKING:
    from facere._collect import Project


class TargetForm(enum.Enum):
    """How a Target's text names what it builds: `TYPED` as the command line gave it, or, for a definition chosen by default or reached through a typed target already, as an `OUTPUT` key of a rule or as a `TASK`'s Definition.target."""

    TYPED = enum.auto()
    OUTPUT = enum.auto()
    TASK = enum.auto()


class Target(NamedTuple):
    """Something to build: `text`, in `form`."""

    text: str
    form: TargetForm


def plan(project: Project, root: str, targets: list[str]) -> list[Target]:
    """Return `targets` as typed, or else what a bare `fac` builds, raising FacereError for a target that sets a variable, one the name grammar rejects, and one that resolves to nothing."""
    if not targets:
        defaults = _expand_groups(project, root, project.names.resolve_defaults())
        return [_to_target(definition) for definition in defaults]
    _validate_no_assignments(targets)
    errors = []
    unknown = []
    notes = []
    for text in targets:
        try:
            found = _find_typed(project, root, text)
        except TargetError as error:
            errors.append(Diagnostic(None, str(error)))
            continue
        if found is None:
            unknown.append(text)
            notes.extend(_suggest_path(project, root, text))
    if unknown:
        listed = ", ".join(repr(target) for target in unknown)
        names = ", ".join(sorted([*project.by_name, *(group.target for group in project.groups)]))
        if names:
            notes.append(Note(None, f"names: {names}"))
        errors.append(Diagnostic(None, f"unknown target {listed}", tuple(notes)))
    if errors:
        raise FacereError(*errors)
    return [Target(text, TargetForm.TYPED) for text in targets]


def resolve(project: Project, root: str, target: Target) -> list[Definition]:
    """Return the definitions `target`, which plan accepted, names in `project`, which are none where a definition is gone since the project was first loaded."""
    if target.form is TargetForm.TASK:
        return [task for task in project.definitions if task.is_task and task.target == target.text]
    if target.form is TargetForm.OUTPUT:
        step = project.graph.producers.get(target.text)
        return [] if step is None else [project.definitions[step]]
    return _find_typed(project, root, target.text) or []


def resolve_all(project: Project, root: str, targets: list[str]) -> list[Definition]:
    """Return the definitions `targets` name in `project`, or a bare `fac` builds where it is empty, in target order, raising FacereError as plan does."""
    return [
        found for target in plan(project, root, targets) for found in resolve(project, root, target)
    ]


def _to_target(definition: Definition) -> Target:
    """Return the target building `definition` alone: a task by its name, a rule by its first output."""
    if definition.is_task:
        return Target(definition.target, TargetForm.TASK)
    return Target(definition.keys[0], TargetForm.OUTPUT)


def _validate_no_assignments(targets: list[str]) -> None:
    """Raise FacereError where a target sets a variable, as `NAME=value` does for Make."""
    assignments = [target for target in targets if is_assignment(target)]
    if not assignments:
        return
    others = [target for target in targets if not is_assignment(target)]
    listed = ", ".join(repr(assignment) for assignment in assignments)
    sets = "sets a variable" if len(assignments) == 1 else "set variables"
    example = shlex.join(["fac", *others, "--", *assignments])
    message = (
        f"{listed} {sets}, though Facere takes none: write task arguments after --, as in {example}"
    )
    raise FacereError(Diagnostic(None, message))


def _find_typed(project: Project, root: str, text: str) -> list[Definition] | None:
    """Return the definitions the command-line target `text` names, each group expanded, or None where it names nothing. Raises TargetError where the name grammar rejects it."""
    members = _find_members(project, root, text, ())
    return None if members is None else _expand_groups(project, root, members)


def _find_members(
    project: Project, root: str, text: str, space: tuple[str, ...]
) -> Sequence[Definition | Group] | None:
    """Return the definitions and groups the target `text` names, resolving a name without `::` within the scope `space`, or None where it names nothing. Raises TargetError where the name grammar rejects it."""
    # A path may end in brackets too, as a route directory such as `app/[slug]` does.
    writer = project.find_virtual_writer(text.replace("\\", "/"), root)
    if writer is not None:
        return [writer]
    parsed = parse_target(text)
    if parsed.kind is TargetKind.PATH:
        return _find_path(project, root, parsed.name)
    if parsed.fac_py is not None:
        found_space = project.names.find_space(normalize(parsed.fac_py.replace("\\", "/"), root))
        if found_space is None:
            return None
        space = found_space
    found = project.names.resolve(space, parsed.name)
    if found is None or parsed.key is None:
        return found
    targets = {member.target for member in found}
    if len(targets) != 1:
        return None
    writer = project.find_virtual_writer(f"{targets.pop()}[{parsed.key}]", root)
    return None if writer is None else [writer]


def _expand_groups(
    project: Project, root: str, members: Iterable[Definition | Group]
) -> list[Definition]:
    """Return `members` with each group replaced by what its targets build, in order, each definition once, at its first position."""
    return list(dict.fromkeys(_iter_expanded(project, root, members)))


def _iter_expanded(
    project: Project, root: str, members: Iterable[Definition | Group]
) -> Iterator[Definition]:
    for member in members:
        if not isinstance(member, Group):
            yield member
            continue
        for target in member.targets:
            found = _find_members(project, root, target, member.space)
            assert found is not None, "collection fails a group target that resolves to nothing"
            yield from _iter_expanded(project, root, found)


def validate_groups(project: Project, root: str) -> list[Diagnostic]:
    """Return an error for each group target that resolves to nothing in `project`, and for each cycle of groups naming each other."""
    errors = []
    named: dict[Group, list[tuple[str, Group]]] = {}
    for group in project.groups:
        named[group] = []
        for target in group.targets:
            found = _find_members(project, root, target, group.space)
            if found is None:
                message = f"{group.label} names the target {target!r}, which resolves to nothing"
                errors.append(diagnose(group, message))
                continue
            named[group].extend((target, member) for member in found if isinstance(member, Group))
    errors.extend(_build_group_cycle_error(cycle, named) for cycle in _find_cycles(named))
    return errors


def _find_cycles(named: dict[Group, list[tuple[str, Group]]]) -> list[list[Group]]:
    """Return each cycle of the groups in `named`, which maps each group to the groups its targets name."""
    cycles: list[list[Group]] = []
    done: set[Group] = set()
    path: list[Group] = []

    def visit(group: Group) -> None:
        if group in path:
            cycles.append(path[path.index(group) :])
            return
        if group in done:
            return
        path.append(group)
        for _, inner in named[group]:
            visit(inner)
        path.pop()
        done.add(group)

    for group in named:
        visit(group)
    return cycles


def _build_group_cycle_error(
    cycle: list[Group], named: dict[Group, list[tuple[str, Group]]]
) -> Diagnostic:
    loop = " -> ".join(group.target for group in [*cycle, cycle[0]])
    notes = []
    for index, group in enumerate(cycle):
        inner = cycle[(index + 1) % len(cycle)]
        target = next(target for target, member in named[group] if member == inner)
        notes.append(Note(group.location, f"{group.label} names {target!r}"))
    return diagnose(cycle[0], f"group cycle: {loop}", tuple(notes))


def _find_path(project: Project, root: str, text: str) -> list[Definition] | None:
    """Return what the path `text` builds, or None where it builds nothing: the rule outputting it, else every rule writing to the FileStore there, else the rule outputting a directory that holds it, else every rule with an output inside it. A trailing separator changes nothing, since collection lets no other rule output inside a rule's directory output."""
    path = normalize(text.replace("\\", "/"), root)
    step = project.graph.producers.get(path)
    if step is not None:
        return [project.definitions[step]]
    writers = project.find_store_writers(path)
    if writers:
        return writers
    holder = project.find_holder(path)
    if holder is not None:
        return [holder]
    return project.find_rules_within(path) or None


def _suggest_path(project: Project, root: str, text: str) -> list[Note]:
    """Return the note pointing at the path that `text`, a name resolving to nothing, would build as a path, if any."""
    parsed = parse_target(text)
    if parsed.kind is not TargetKind.NAME or parsed.key is not None or is_pattern(parsed.name):
        return []
    if _find_path(project, root, text) is None:
        return []
    path = normalize(text, root)
    is_output = path in project.graph.producers or bool(project.find_store_writers(path))
    if is_output and not os.path.isdir(os.path.join(root, text)):
        return [Note(None, f"{text} is a file: write ./{text} to build it")]
    return [Note(None, f"{text} is a directory: write {text}/ to build what lies in it")]


def validate_task_args(resolved: list[Definition], task_args: tuple[str, ...] | None) -> None:
    """Raise unless `task_args`, the arguments after `--`, are None or empty, or a task among the `resolved` targets takes fac.Args to receive them."""
    if not bool(task_args):
        return
    tasks = list(dict.fromkeys(definition for definition in resolved if definition.is_task))
    if any(task.args_slot is not None for task in tasks):
        return
    if not tasks:
        raise FacereError(
            Diagnostic(
                None,
                "-- passes arguments to the tasks among the targets, which name none",
            )
        )
    first, *others = tasks
    raise FacereError(
        Diagnostic(
            first.location,
            f"{first.label} takes no arguments, and -- passes some",
            tuple(Note(task.location, f"{task.label} takes none either") for task in others),
        )
    )


def take_batch(
    project: Project, root: str, pending: list[Target]
) -> tuple[list[Definition], Definition | None, list[Target]]:
    """Return the rules the leading targets of `pending` name, the task that ends their run, if any, and the targets after it. Where the task lies partway through what one target resolves to, the definitions after it lead the targets returned, as resolved now.

    Raises FacereError for a typed target that resolves to nothing in `project`, as one may once a task changed what a fac.py defines.
    """
    typed = [target.text for target in pending if target.form is TargetForm.TYPED]
    if typed:
        plan(project, root, typed)
    rules: list[Definition] = []
    for index, target in enumerate(pending):
        found = resolve(project, root, target)
        for position, definition in enumerate(found):
            if definition.is_task:
                rest = [_to_target(later) for later in found[position + 1 :]]
                return rules, definition, [*rest, *pending[index + 1 :]]
            rules.append(definition)
    return rules, None, []

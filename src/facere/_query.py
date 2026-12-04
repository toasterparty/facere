"""The query modes: what the project defines, what targets resolve to, the paths their definitions read or write, or which of their rules are stale, printed without executing a recipe."""

import inspect
import os
import shlex
from collections.abc import Callable, Iterable, Iterator

from facere import _state
from facere._build import Checked
from facere._collect import Project
from facere._define import Definition
from facere._names import Group
from facere._reasons import format_reason
from facere._targets import plan, resolve, resolve_all


def list_names(project: Project) -> list[str]:
    """Return a line per name `project` defines, in definition order, then a line per group, in declaration order.

    A line holds the name, then ` (default)` for a default of its scope, ` (N rules)` for a name several rules answer to, and ` -- ARGS` for a task taking fac.Args, then two spaces and the first line of its docstring, where it has one. A group's line holds its targets after ` = `, quoted for the shell where needed.
    """
    by_target: dict[str, list[Definition]] = {}
    for definition in project.definitions:
        by_target.setdefault(definition.target, []).append(definition)
    lines = [_format_name(definitions) for definitions in by_target.values()]
    lines.extend(_format_group(group) for group in project.groups)
    return lines


def list_targets(project: Project, root: str, targets: list[str]) -> list[str]:
    """Return a block per target of `targets`: the target as typed and a colon, then a line per definition it resolves to, indented two spaces, naming a rule's first output too. Raises FacereError as a build would for a target in error."""
    lines = []
    for target in plan(project, root, targets):
        lines.append(f"{target.text}:")
        lines.extend(f"  {_format_definition(found)}" for found in resolve(project, root, target))
    return lines


def list_inputs(project: Project, state_path: str, root: str, targets: list[str]) -> list[str]:
    """Return the absolute path of every input of the definitions `targets` resolve to, each once, at its first position, in target order: those each declares, input and order-only, then those its rule's record in the state at `state_path` holds as found. A virtual input prints as its FileStore's path, and as nothing in another store, as a virtual source does. Raises FacereError as a build would for a target in error."""
    found_inputs = _load_found_inputs(state_path)

    def iter_inputs(definition: Definition) -> Iterator[str]:
        yield from definition.inputs
        yield from definition.order_only
        yield from _iter_file_stores(project, definition.virtual_inputs)
        yield from found_inputs.get(_state.calc_key(definition.keys), ())

    return _list_paths(project, root, targets, iter_inputs)


def list_outputs(project: Project, root: str, targets: list[str]) -> list[str]:
    """Return the absolute path of every output of the definitions `targets` resolve to, each once, at its first position, in target order, a task having none. A virtual output prints as its FileStore's path, and as nothing in another store. Raises FacereError as a build would for a target in error."""

    def iter_outputs(definition: Definition) -> Iterator[str]:
        yield from definition.outputs
        yield from _iter_file_stores(project, definition.virtual_outputs)

    return _list_paths(project, root, targets, iter_outputs)


def format_check(checked: Checked) -> list[str]:
    """Return a line per stale rule, `stale: LABEL: REASON`, then a line per rule that may execute once stale rules upstream do, `after: LABEL: after LABEL, LABEL`, each in definition order."""
    lines = [
        f"stale: {rule.label}: {format_reason(explanation)}"
        for rule, explanation in checked.stale.items()
    ]
    lines.extend(
        f"after: {rule.label}: after {', '.join(other.label for other in upstream)}"
        for rule, upstream in checked.after.items()
        if upstream
    )
    return lines


def format_list_json(
    project: Project, state_path: str, root: str, out_dir: str, targets: list[str]
) -> str:
    """Return the JSON object --list --json prints, with a record per rule and task `targets` resolve to, or where empty, that `project` defines, in definition order. Raises FacereError as a build would for a target in error."""
    definitions = project.definitions
    if targets:
        found = set(resolve_all(project, root, targets))
        definitions = [definition for definition in definitions if definition in found]
    found_inputs = _load_found_inputs(state_path)
    records = [_build_record(project, root, found_inputs, definition) for definition in definitions]
    return _format_document(root, out_dir, records)


def format_check_json(
    project: Project, state_path: str, root: str, out_dir: str, checked: Checked
) -> str:
    """Return the JSON object --check --json prints, with a record per rule the check reached, in definition order, each also holding `stale`, why it would execute, empty where it is current, and `after`, the ids of the rules upstream that a build executes first and that decide whether it executes."""
    found_inputs = _load_found_inputs(state_path)
    records = []
    for rule in checked.reached:
        record = _build_record(project, root, found_inputs, rule)
        explanation = checked.stale.get(rule)
        record["stale"] = (
            []
            if explanation is None
            else [{"reason": str(explanation.word), "detail": explanation.detail}]
        )
        record["after"] = [_calc_id(other) for other in checked.after.get(rule, ())]
        records.append(record)
    return _format_document(root, out_dir, records)


def _format_document(root: str, out_dir: str, records: list[dict[str, object]]) -> str:
    # Imported here, since only --json needs it.
    import json

    return json.dumps({"root": root, "out": out_dir, "records": records}, ensure_ascii=False)


def _load_found_inputs(state_path: str) -> dict[tuple[str, ...], tuple[str, ...]]:
    """Return the inputs each rule's record in the state at `state_path` holds as found, by the record's key."""
    records = _state.load(state_path).records
    return {key: tuple(path for path, _ in record.trace.found) for key, record in records.items()}


def _build_record(
    project: Project,
    root: str,
    found_inputs: dict[tuple[str, ...], tuple[str, ...]],
    definition: Definition,
) -> dict[str, object]:
    location = definition.location
    return {
        "id": _calc_id(definition),
        "name": definition.target,
        "kind": "task" if definition.is_task else "rule",
        "doc": inspect.getdoc(definition.fn),
        "default": definition.is_default,
        "location": {
            "file": os.path.relpath(location.path, root).replace(os.sep, "/"),
            "line": location.line,
            "column": location.column,
        },
        "inputs": [
            *({"kind": "input", "path": path} for path in definition.inputs),
            *({"kind": "order-only", "path": path} for path in definition.order_only),
            *(_build_virtual_input(project, key) for key in definition.virtual_inputs),
            *(_build_virtual_source(project, key) for key in definition.virtual_sources),
            *(
                {"kind": "added", "path": path}
                for path in found_inputs.get(_state.calc_key(definition.keys), ())
            ),
        ],
        "outputs": [
            *({"path": path} for path in definition.outputs),
            *(_build_virtual_output(project, key) for key in definition.virtual_outputs),
        ],
    }


def _calc_id(definition: Definition) -> str:
    """Return the target that builds `definition` alone: a rule's first output as messages show it, a task's name."""
    return definition.target if definition.is_task else definition.shown_outputs[0]


def _build_virtual_input(project: Project, key: str) -> dict[str, object]:
    entry = project.virtuals[key]
    return {"kind": "input", "store": project.stores[entry.store].name, "key": repr(entry.key)}


def _build_virtual_source(project: Project, key: str) -> dict[str, object]:
    entry = project.sources[key]
    # A callable object or a functools.partial has no qualified name of its own.
    fingerprint = getattr(entry.fingerprint, "__qualname__", None) or repr(entry.fingerprint)
    return {"kind": "input", "fingerprint": fingerprint, "key": repr(entry.key)}


def _build_virtual_output(project: Project, key: str) -> dict[str, object]:
    entry = project.virtuals[key]
    return {
        "id": entry.text,
        "store": project.stores[entry.store].name,
        "key": repr(entry.key),
    }


def _list_paths(
    project: Project,
    root: str,
    targets: list[str],
    iter_paths: Callable[[Definition], Iterable[str]],
) -> list[str]:
    paths = (
        path
        for definition in resolve_all(project, root, targets)
        for path in iter_paths(definition)
    )
    return [os.path.normpath(os.path.join(root, path)) for path in dict.fromkeys(paths)]


def _iter_file_stores(project: Project, keys: Iterable[str]) -> Iterator[str]:
    """Yield the path of the FileStore holding each virtual output of `keys` held in one."""
    for key in keys:
        path = project.stores[project.virtuals[key].store].path
        if path is not None:
            yield path


def _format_name(definitions: list[Definition]) -> str:
    """Return the line naming `definitions`, which share one target."""
    first = definitions[0]
    line = first.target
    if any(definition.is_default for definition in definitions):
        line += " (default)"
    if len(definitions) > 1:
        line += f" ({len(definitions)} rules)"
    if first.args_slot is not None:
        line += " -- ARGS"
    doc = inspect.getdoc(first.fn) or ""
    if doc:
        line += f"  {doc.splitlines()[0]}"
    return line


def _format_group(group: Group) -> str:
    default = " (default)" if group.is_default else ""
    return f"{group.target}{default} = {shlex.join(group.targets)}"


def _format_definition(definition: Definition) -> str:
    if definition.is_task:
        return definition.target
    return f"{definition.target} ({definition.shown_outputs[0]})"

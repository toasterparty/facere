"""The targets of an invocation: which definitions each names, and how they split into batches of rules, each ended by a task."""

from facere._collect import Project
from facere._context import normalize
from facere._define import Definition
from facere._diagnostics import Diagnostic, FacereError, Note


class Target:
    """Something to build: `text` as the command line gave it where `is_typed`, or else an output of a rule, or the name of a task, that was built by default when the invocation started."""

    __slots__ = ("is_path", "is_typed", "text")

    def __init__(self, text: str, is_typed: bool, is_path: bool) -> None:
        self.text = text
        self.is_typed = is_typed
        self.is_path = is_path


def plan(project: Project, root: str, targets: list[str]) -> list[Target]:
    """Return `targets` as typed, or the default ones, raising FacereError for each typed one that resolves to nothing."""
    if not targets:
        definitions = project.definitions
        defaults = [definition for definition in definitions if definition.is_default]
        chosen = defaults or [definition for definition in definitions if not definition.is_task]
        return [
            Target(definition.name, False, False)
            if definition.is_task
            else Target(definition.keys[0], False, True)
            for definition in chosen
        ]
    planned = [Target(target, True, "/" in target or "\\" in target) for target in targets]
    unknown = [target.text for target in planned if not resolve(project, root, target)]
    if unknown:
        listed = ", ".join(repr(target) for target in unknown)
        names = ", ".join(sorted(project.by_name))
        notes = (Note(None, f"names: {names}"),) if names else ()
        raise FacereError(Diagnostic(None, f"unknown target {listed}", notes))
    return planned


def resolve(project: Project, root: str, target: Target) -> list[Definition]:
    """Return the definitions `target` names in `project`, which are none where a default target is gone since the project was first loaded."""
    if not target.is_typed:
        if not target.is_path:
            return [task for task in project.by_name.get(target.text, []) if task.is_task]
        step = project.graph.producers.get(target.text)
        return [] if step is None else [project.definitions[step]]
    text = target.text.replace("\\", "/")
    writer = project.find_virtual_writer(text, root)
    # A path may end in brackets too, as a route directory such as `app/[slug]` does.
    if writer is not None:
        return [writer]
    if not target.is_path:
        return project.by_name.get(target.text, [])
    path = normalize(text, root)
    step = project.graph.producers.get(path)
    if step is not None:
        return [project.definitions[step]]
    return project.find_store_writers(path)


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
    """Return the rules the leading targets of `pending` name, the task that ends their run, if any, and the targets after it.

    Raises FacereError for a typed target that resolves to nothing in `project`, as one may once a task changed what a fac.py defines.
    """
    typed = [target.text for target in pending if target.is_typed]
    if typed:
        plan(project, root, typed)
    rules: list[Definition] = []
    for index, target in enumerate(pending):
        for definition in resolve(project, root, target):
            if definition.is_task:
                return rules, definition, pending[index + 1 :]
            rules.append(definition)
    return rules, None, []

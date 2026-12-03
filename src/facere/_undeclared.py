"""The undeclared-path check: a rule's recipe fails when it uses a file under the root, or a path a rule outputs, that its rule doesn't declare and its recipe hasn't reported."""

import os
import re

from facere._context import (
    Context,
    Recipe,
    UndeclaredUse,
    calc_path_key,
    find_project_path,
    is_in_hidden_dir,
    is_within_any,
    normalize,
)

_FLAG_SEPARATORS = re.compile("[=,]")


class UndeclaredPathError(Exception):
    pass


def validate_command_args(
    context: Context, recipe: Recipe, argv: list[str], cwd: str | None
) -> None:
    """Raise UndeclaredPathError for a path in `argv` that the rule executing `recipe` doesn't declare: a program holding a separator, against the root, or an argument or its parts split at `=` and `,`, against `cwd`."""
    if recipe.is_task:
        return
    program, *args = argv
    if "/" in program or os.sep in program:
        _validate_used(context, recipe, program, "ran")
    for arg in args:
        for part in {arg, *_FLAG_SEPARATORS.split(arg)} - {""}:
            _validate_used(context, recipe, os.path.join(cwd or "", part), "gave a command")


def validate_program(context: Context, recipe: Recipe, program: str) -> None:
    """Raise UndeclaredPathError when the resolved, absolute `program` is one the rule executing `recipe` doesn't declare."""
    if not recipe.is_task:
        _validate_used(context, recipe, program, "ran")


def validate_opened(
    context: Context, recipe: Recipe, path: str, *, is_read: bool, is_written: bool
) -> None:
    """Raise UndeclaredPathError when the rule executing `recipe` doesn't declare the absolute `path`, which its recipe is about to open, unless only to write it. A path written is exempt from then on."""
    key = calc_path_key(normalize(path, context.root))
    if is_read and key not in recipe.shared_modules:
        _validate_used(context, recipe, path, "opened")
    if is_written:
        recipe.written.add(key)


def _validate_used(context: Context, recipe: Recipe, path: str, action: str) -> None:
    # Resolved first, so a path that leaves the root and comes back in counts as the file it names.
    relative = normalize(os.path.abspath(path), context.root)
    key = calc_path_key(relative)
    is_exempt = (
        is_within_any(key, recipe.tracked)
        or is_within_any(key, recipe.order_only)
        or key in recipe.exempt
        or key in recipe.reported_keys
        or key in recipe.written
    )
    if is_exempt:
        return
    if is_within_any(key, recipe.output_keys) or _is_project_file(context, relative):
        reason = f"its recipe {action} {relative}, which no fac.Input parameter declares"
        recipe.undeclared = recipe.undeclared or UndeclaredUse(relative, reason)
        raise UndeclaredPathError(reason)


def _is_project_file(context: Context, relative: str) -> bool:
    """Say whether `relative` is a file under the root, outside the output directory and any hidden directory, where a virtual environment lives."""
    absolute = os.path.join(context.root, relative)
    if find_project_path(context.root, context.out_dir, absolute) is None:
        return False
    return not is_in_hidden_dir(relative) and os.path.isfile(absolute)

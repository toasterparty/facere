"""The audit hook, which routes the PEP 578 events Facere follows: what a rule's recipe opens to the undeclared-path check, what collection opens and lists to a watch's observation, a thread's start to the recipe that started it, and `breakpoint()` in a rule's recipe to the terminal."""

import os
import sys
import threading
from typing import NamedTuple, cast

from facere._context import find_context
from facere._observed import note_listed, note_read
from facere._output import ensure_held_for_debugger
from facere._undeclared import validate_opened

_WRITE_ACCESS = os.O_WRONLY | os.O_RDWR
# What threading.Thread.start raises, before Python 3.13 and from it, each with the thread's bound method first.
_THREAD_STARTS = ("_thread.start_new_thread", "_thread.start_joinable_thread")

_is_audit_hook_added = False


class _Opened(NamedTuple):
    """What an `open` event opens: the absolute path, and whether to read it, write it, or both."""

    path: str
    is_read: bool
    is_written: bool


def ensure_audit_hook() -> None:
    """Add the hook, once per process, since PEP 578 hooks can't be removed."""
    global _is_audit_hook_added
    if not _is_audit_hook_added:
        sys.addaudithook(_on_audit)
        _is_audit_hook_added = True


def _on_audit(event: str, args: tuple[object, ...]) -> None:
    if event == "open":
        _on_open(args)
    elif event in _THREAD_STARTS:
        _on_thread_start(args)
    elif event == "os.scandir":
        _on_scandir(args)
    elif event == "builtins.breakpoint":
        _on_breakpoint()


def _on_open(args: tuple[object, ...]) -> None:
    context = find_context()
    if context is None:
        return
    if context.is_loading:
        observed = context.observed
        if observed is None:
            return
        opened = _decode_open(args)
        if opened is not None and opened.is_read:
            note_read(observed, context, opened.path)
        return
    # Only the thread a rule's recipe executes on has one, so rules executing at once are each checked against their own.
    recipe = context.find_rule_recipe()
    if recipe is None or recipe.is_calling_store:
        return
    opened = _decode_open(args)
    if opened is not None:
        validate_opened(
            context, recipe, opened.path, is_read=opened.is_read, is_written=opened.is_written
        )


def _decode_open(args: tuple[object, ...]) -> _Opened | None:
    path, _, flags = args
    if not isinstance(path, str | bytes | os.PathLike) or not isinstance(flags, int):
        return None
    access = flags & _WRITE_ACCESS
    return _Opened(_to_absolute(path), access != os.O_WRONLY, access != os.O_RDONLY)


def _on_scandir(args: tuple[object, ...]) -> None:
    context = find_context()
    if context is None or not context.is_loading or context.observed is None:
        return
    (path,) = args
    if path is None:
        path = "."
    if isinstance(path, str | bytes | os.PathLike):
        note_listed(context.observed, context, _to_absolute(path))


def _to_absolute(path: object) -> str:
    return os.path.abspath(os.fsdecode(cast("str | bytes | os.PathLike[str]", path)))


def _on_breakpoint() -> None:
    context = find_context()
    # Python's own hook reads the variable on every call, and 0 makes breakpoint() do nothing.
    if context is None or os.environ.get("PYTHONBREAKPOINT") == "0":
        return
    recipe = context.find_rule_recipe()
    if recipe is not None:
        ensure_held_for_debugger(context, recipe)


def _on_thread_start(args: tuple[object, ...]) -> None:
    context = find_context()
    thread = getattr(args[0], "__self__", None) if args else None
    if context is not None and isinstance(thread, threading.Thread):
        context.note_started(thread)

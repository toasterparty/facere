"""Loading the root's fac.py in-process: the interpreter's working directory, import path, and bytecode cache around it, the modules it imports, and which of them are the project's own code."""

from __future__ import annotations

import ast
import contextlib
import importlib
import importlib.util
import os
import sys
import types
from collections.abc import Generator
from typing import NamedTuple

from facere import _bytecode
from facere._audit import ensure_audit_hook
from facere._context import Context, Location, find_project_path, is_hidden, is_under_root
from facere._diagnostics import Diagnostic, FacereError, Note
from facere._hash import parse

_MODULE_NAME = "__fac__"


class Loaded(NamedTuple):
    """What loading the root's fac.py left: its module's globals, and the project's own source files it imported, itself included, sorted."""

    module_globals: dict[str, object]
    sources: list[str]


class Loader:
    """Loads the root's fac.py, as often as the invocation collects the project."""

    def __init__(self, context: Context, saved_modules: dict[str, types.ModuleType]) -> None:
        self._context = context
        self._saved_modules = saved_modules
        self._has_loaded = False

    def load(self) -> Loaded:
        """Execute the root's fac.py, first forgetting what an earlier load declared and the modules it imported from the root."""
        context = self._context
        if self._has_loaded:
            context.forget_collection()
            _forget_modules(context.root, self._saved_modules)
            importlib.invalidate_caches()
        self._has_loaded = True
        _bytecode.ensure_checked(context.root)
        if context.observed is not None:
            ensure_audit_hook()
        context.is_loading = True
        try:
            return _execute(context)
        finally:
            context.is_loading = False


@contextlib.contextmanager
def enter_root(context: Context) -> Generator[Loader]:
    """Run from the root, importable and caching bytecode under the state directory, then restore the interpreter and forget the modules imported from the root. Yields the loader of the root's fac.py, which keeps the modules imported before."""
    root = context.root
    start_dir = os.getcwd()
    saved_path = list(sys.path)
    saved_prefix = sys.pycache_prefix
    saved_modules = dict(sys.modules)
    try:
        os.chdir(root)
        sys.path.append(root)
        # The import system caches directory listings, which a coarse mtime may leave stale across in-process invocations.
        importlib.invalidate_caches()
        sys.pycache_prefix = os.path.abspath(os.path.join(root, context.pycache_dir))
        yield Loader(context, saved_modules)
    finally:
        os.chdir(start_dir)
        sys.path[:] = saved_path
        sys.pycache_prefix = saved_prefix
        _forget_modules(root, saved_modules)


def validate_imports(
    context: Context, sources: list[str], trees: dict[str, ast.Module], errors: list[Diagnostic]
) -> None:
    """Fail each import in `sources` that resolves outside the root, though the root holds a module of that name, parsing each into `trees`."""
    for path in sources:
        for node in ast.walk(parse(path, trees)):
            if not isinstance(node, ast.Import | ast.ImportFrom):
                continue
            location = Location(path, node.lineno, node.col_offset + 1)
            for name in _find_imported_names(node):
                diagnostic = _check_import(context, location, name)
                if diagnostic is not None:
                    errors.append(diagnostic)


def is_project_code(context: Context, value: types.ModuleType | types.FunctionType) -> bool:
    """Say whether `value` is a module or function the project wrote, rather than Facere, the standard library, or an installed package."""
    if isinstance(value, types.FunctionType):
        path = value.__code__.co_filename
    else:
        path = getattr(value, "__file__", None)
    # A function that exec defined in a namespace without __name__ has no module.
    module = (value.__name__ if isinstance(value, types.ModuleType) else value.__module__) or ""
    if module == "facere" or module.startswith("facere."):
        return False
    if isinstance(path, str):
        return _is_project_source(context, os.path.abspath(path))
    # A namespace package, a directory without __init__.py, has no file.
    directories = getattr(value, "__path__", ()) if isinstance(value, types.ModuleType) else ()
    return any(
        _is_project_path(context, os.path.abspath(directory))
        for directory in directories
        if isinstance(directory, str)
    )


def _execute(context: Context) -> Loaded:
    already_imported = set(sys.modules)
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, context.fac_py)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    with open(context.fac_py, "rb") as file:
        source = file.read()
    try:
        exec(compile(source, context.fac_py, "exec"), module.__dict__)  # noqa: S102 - running fac.py is collection
    except FacereError:
        raise
    except SyntaxError as error:
        location = Location(error.filename or context.fac_py, error.lineno or 1, error.offset or 1)
        raise FacereError(Diagnostic(location, f"invalid syntax: {error.msg}")) from None
    except (Exception, SystemExit) as error:  # noqa: BLE001 - any error in fac.py fails collection
        raise _to_load_error(context, error) from None
    paths = {context.fac_py}
    for name, imported in list(sys.modules.items()):
        path = getattr(imported, "__file__", None)
        if (
            name not in already_imported
            and isinstance(path, str)
            and _is_project_source(context, path)
        ):
            paths.add(os.path.abspath(path))
    return Loaded(module.__dict__, sorted(paths))


def _to_load_error(context: Context, error: BaseException) -> FacereError:
    import traceback

    frames = traceback.extract_tb(error.__traceback__)
    in_fac_py = [frame for frame in frames if frame.filename == context.fac_py]
    first = frames.index(in_fac_py[0]) if in_fac_py else 0
    report = traceback.TracebackException.from_exception(error)
    report.stack = traceback.StackSummary.from_list(frames[first:])
    location = None
    if in_fac_py:
        innermost = in_fac_py[-1]
        location = Location(context.fac_py, innermost.lineno or 1, (innermost.colno or 0) + 1)
    message = f"loading fac.py raised {type(error).__name__}"
    return FacereError(Diagnostic(location, message), detail="".join(report.format()))


def _find_imported_names(node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name.partition(".")[0] for alias in node.names]
    if node.level == 0 and node.module is not None:
        return [node.module.partition(".")[0]]
    return []


def _check_import(context: Context, location: Location, name: str) -> Diagnostic | None:
    candidates = [(f"{name}.py", f"{name}.py"), (f"{name}/__init__.py", f"{name}/")]
    held = [shown for path, shown in candidates if os.path.isfile(os.path.join(context.root, path))]
    module = sys.modules.get(name)
    if not held or module is None or _is_from_root(context.root, module):
        return None
    cause = f"since an earlier sys.path entry shadows {held[0]}"
    path = getattr(module, "__file__", None)
    if not isinstance(path, str):
        message = (
            f"import {name} resolves to a built-in module, though the root holds {held[0]}, {cause}"
        )
        return Diagnostic(location, message)
    message = f"import {name} resolves outside the root, though the root holds {held[0]}, {cause}"
    return Diagnostic(location, message, (Note(Location(path, 1, 1), f"{name} resolves here"),))


def _is_from_root(root: str, module: types.ModuleType) -> bool:
    """Say whether `module` was imported from under `root`, a namespace package by any of its directories."""
    paths = [getattr(module, "__file__", None), *getattr(module, "__path__", ())]
    return any(isinstance(path, str) and is_under_root(path, root) for path in paths)


def _is_project_source(context: Context, path: str) -> bool:
    """Say whether `path` is Python the project wrote: under the root, outside the output directory, and in no hidden directory, where a virtual environment lives."""
    return path.endswith(".py") and _is_project_path(context, path)


def _is_project_path(context: Context, path: str) -> bool:
    relative = find_project_path(context.root, context.out_dir, path)
    return relative is not None and not is_hidden(relative)


def _forget_modules(root: str, saved_modules: dict[str, types.ModuleType]) -> None:
    for name, module in list(sys.modules.items()):
        if name in saved_modules:
            continue
        if name == _MODULE_NAME or _is_from_root(root, module):
            del sys.modules[name]
    if _MODULE_NAME in saved_modules:
        sys.modules[_MODULE_NAME] = saved_modules[_MODULE_NAME]

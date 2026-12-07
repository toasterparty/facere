"""Loading every fac.py under the root in-process: the interpreter's working directory, import path, and bytecode cache around them, the walk that finds them, the modules they import, and which of those are the project's own code."""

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

from facere import _bytecode, _state
from facere._audit import ensure_audit_hook
from facere._cache import DirectoryListings
from facere._context import (
    FAC_PY_NAME,
    Context,
    FacPy,
    Location,
    find_project_path,
    is_hidden,
    is_under_root,
)
from facere._diagnostics import Diagnostic, FacereError, Note
from facere._hash import parse
from facere._match import matches_directory
from facere._names import is_name_part
from facere._observed import note_walked

_MODULE_NAME = "__fac__"
# A fac.py below the root runs as `__fac__:lib/fac.py`, a name no import statement can spell.
_MODULE_PREFIX = f"{_MODULE_NAME}:"


class Loaded(NamedTuple):
    """What loading the fac.py files left: each one's module globals by its absolute path, the files in load order, and the project's own source files they imported, themselves included, sorted."""

    module_globals: dict[str, dict[str, object]]
    fac_pys: tuple[FacPy, ...]
    sources: list[str]


class Loader:
    """Loads the fac.py files, as often as the invocation collects the project."""

    def __init__(self, context: Context, saved_modules: dict[str, types.ModuleType]) -> None:
        self._context = context
        self._saved_modules = saved_modules
        self._has_loaded = False

    def load(self) -> Loaded:
        """Execute the root's fac.py, then every other the walk finds, first forgetting what an earlier load declared and the modules it imported from the root. Raises one FacereError holding every file's load error once all have loaded."""
        context = self._context
        if self._has_loaded:
            context.forget_collection()
            _forget_modules(context.root, self._saved_modules)
            importlib.invalidate_caches()
        self._has_loaded = True
        _bytecode.ensure_checked(context.root)
        if context.observed is not None:
            ensure_audit_hook()
        return _load_all(context)


def ensure_listings(context: Context) -> DirectoryListings:
    """Return the invocation's directory listings, reading those the state saved the first time."""
    if context.listings is None:
        context.listings = DirectoryListings(
            context.root, _state.load_directories(context.state_path), context.file_systems
        )
    return context.listings


@contextlib.contextmanager
def enter_root(context: Context) -> Generator[Loader]:
    """Run from the root, importable and caching bytecode under the state directory, then restore the interpreter and forget the modules imported from the root. Yields the loader of the fac.py files, which keeps the modules imported before."""
    root = context.root
    start_dir = os.getcwd()
    saved_path = list(sys.path)
    saved_prefix = sys.pycache_prefix
    saved_modules = dict(sys.modules)
    try:
        with context.timing("enter"):
            os.chdir(root)
            sys.path.append(root)
            # The import system caches directory listings, which a coarse mtime may leave stale across in-process
            # invocations or after code that wrote a module. Where the invocation started the process, no code but
            # Facere's own ran, and invalidating them would import importlib.metadata, which costs a no-op 5 ms.
            if not context.is_process_start:
                importlib.invalidate_caches()
            sys.pycache_prefix = os.path.abspath(os.path.join(root, context.pycache_dir))
        yield Loader(context, saved_modules)
    finally:
        os.chdir(start_dir)
        sys.path[:] = saved_path
        sys.pycache_prefix = saved_prefix
        _forget_modules(root, saved_modules)


def validate_imports(
    context: Context,
    loaded: Loaded,
    trees: dict[str, ast.Module],
    errors: list[Diagnostic],
) -> None:
    """Fail each import in the loaded sources that resolves outside the root, though the root holds a module of that name, and each that runs a loaded fac.py, parsing each source into `trees`."""
    fac_pys = {os.path.normcase(fac_py.path): fac_py for fac_py in loaded.fac_pys}
    for path in loaded.sources:
        for node in ast.walk(parse(path, trees)):
            if not isinstance(node, ast.Import | ast.ImportFrom):
                continue
            location = Location(path, node.lineno, node.col_offset + 1)
            for name in _find_imported_names(node):
                diagnostic = _check_import(context, location, name)
                if diagnostic is not None:
                    errors.append(diagnostic)
            for name in _find_imported_modules(node):
                diagnostic = _check_fac_py_import(fac_pys, location, name)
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


def _load_all(context: Context) -> Loaded:
    already_imported = set(sys.modules)
    root_fac_py = FacPy(context.fac_py, FAC_PY_NAME, ())
    module_globals: dict[str, dict[str, object]] = {}
    failures: list[FacereError] = []
    _execute(context, root_fac_py, module_globals, failures)
    fac_pys = [root_fac_py]
    # The root's fac.py decides which others load, so a root that failed to load loads no other.
    if not failures:
        with context.timing("walk"):
            fac_pys.extend(_find_fac_pys(context))
        for fac_py in fac_pys[1:]:
            _execute(context, fac_py, module_globals, failures)
    if failures:
        raise FacereError(
            *(diagnostic for failure in failures for diagnostic in failure.diagnostics),
            detail="".join(failure.detail for failure in failures),
        )
    paths = {fac_py.path for fac_py in fac_pys}
    for name, imported in list(sys.modules.items()):
        path = getattr(imported, "__file__", None)
        if (
            name not in already_imported
            and isinstance(path, str)
            and _is_project_source(context, path)
        ):
            paths.add(os.path.abspath(path))
    return Loaded(module_globals, tuple(fac_pys), sorted(paths))


def _find_fac_pys(context: Context) -> list[FacPy]:
    """Return every fac.py below the root but its own, in pre-order with each directory's subdirectories sorted by name, outside hidden directories, the output directory, directories holding Facere's state, linked directories, and those fac.exclude names. A watch's cycle observes each directory walked."""
    found = []
    observed = context.observed
    walked = ensure_listings(context).walk(
        context.out_dir,
        lambda relative: any(matches_directory(parts, relative) for parts in context.exclusions),
    )
    for directory in walked:
        relative = directory.relative
        if observed is not None:
            note_walked(observed, relative, directory.list_names())
        if relative != "." and directory.has_file(FAC_PY_NAME):
            path = os.path.join(context.root, os.path.normpath(relative), FAC_PY_NAME)
            found.append(FacPy(path, f"{relative}/{FAC_PY_NAME}", _calc_scope(relative)))
    return found


def _calc_scope(relative_dir: str) -> tuple[str, ...] | None:
    """Return the name parts of the directory `relative_dir`, relative to the root with `/`, or None where one of its parts is no name part."""
    parts = tuple(relative_dir.split("/"))
    return parts if all(is_name_part(part) for part in parts) else None


def _execute(
    context: Context,
    fac_py: FacPy,
    module_globals: dict[str, dict[str, object]],
    failures: list[FacereError],
) -> None:
    """Execute `fac_py` under its private module name, keeping its globals in `module_globals`, or the error loading it raised in `failures`."""
    is_root = fac_py.path == context.fac_py
    name = _MODULE_NAME if is_root else f"{_MODULE_PREFIX}{fac_py.relative}"
    spec = importlib.util.spec_from_file_location(name, fac_py.path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    context.loading = fac_py
    context.is_loading = True
    timings = context.timings
    try:
        with contextlib.nullcontext() if timings is None else timings.loading(fac_py.relative):
            with open(fac_py.path, "rb") as file:
                source = file.read()
            exec(compile(source, fac_py.path, "exec"), module.__dict__)  # noqa: S102 - running fac.py is collection
    except FacereError as error:
        failures.append(error)
        return
    except SyntaxError as error:
        location = Location(error.filename or fac_py.path, error.lineno or 1, error.offset or 1)
        failures.append(FacereError(Diagnostic(location, f"invalid syntax: {error.msg}")))
        return
    except (Exception, SystemExit) as error:  # noqa: BLE001 - any error in fac.py fails collection
        failures.append(_to_load_error(fac_py, error))
        return
    finally:
        context.is_loading = False
        context.loading = None
    module_globals[fac_py.path] = module.__dict__


def _to_load_error(fac_py: FacPy, error: BaseException) -> FacereError:
    import traceback

    frames = traceback.extract_tb(error.__traceback__)
    in_fac_py = [frame for frame in frames if frame.filename == fac_py.path]
    first = frames.index(in_fac_py[0]) if in_fac_py else 0
    report = traceback.TracebackException.from_exception(error)
    report.stack = traceback.StackSummary.from_list(frames[first:])
    location = None
    if in_fac_py:
        innermost = in_fac_py[-1]
        location = Location(fac_py.path, innermost.lineno or 1, (innermost.colno or 0) + 1)
    message = f"loading {fac_py.relative} raised {type(error).__name__}"
    return FacereError(Diagnostic(location, message), detail="".join(report.format()))


def _find_imported_names(node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name.partition(".")[0] for alias in node.names]
    if node.level == 0 and node.module is not None:
        return [node.module.partition(".")[0]]
    return []


def _find_imported_modules(node: ast.Import | ast.ImportFrom) -> list[str]:
    """Return every module `node` may import by its absolute name: `a.b` for `import a.b`, and `a` and each `a.c` for `from a import c`."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if node.level != 0 or node.module is None:
        return []
    return [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]


def _check_fac_py_import(
    fac_pys: dict[str, FacPy], location: Location, name: str
) -> Diagnostic | None:
    path = getattr(sys.modules.get(name), "__file__", None)
    if not isinstance(path, str):
        return None
    fac_py = fac_pys.get(os.path.normcase(os.path.abspath(path)))
    if fac_py is None:
        return None
    message = f"import {name} runs {fac_py.relative}, which Facere loads as a fac.py of its own: move what modules share into a shared module, such as tools/build.py"
    return Diagnostic(location, message)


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


def _is_fac_py_module(name: str) -> bool:
    return name == _MODULE_NAME or name.startswith(_MODULE_PREFIX)


def _forget_modules(root: str, saved_modules: dict[str, types.ModuleType]) -> None:
    for name, module in list(sys.modules.items()):
        if name in saved_modules:
            continue
        if _is_fac_py_module(name) or _is_from_root(root, module):
            del sys.modules[name]
    # A nested invocation replaced the modules of the fac.py files the invocation around it loaded.
    for name, module in saved_modules.items():
        if _is_fac_py_module(name):
            sys.modules[name] = module

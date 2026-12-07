"""Fingerprints: the digest of what collection knows of each rule, its code, values, and paths, the code of each store it writes to, the project's variables, and its epoch, kept in parts, so -v can name the part that changed."""

from __future__ import annotations

import ast
import hashlib
import inspect
import os
import posixpath
import sys
import types
from collections.abc import Callable, Container, Sequence
from typing import NamedTuple

from facere._context import Context, Settings, calc_path_key, find_project_path
from facere._define import Definition, diagnose
from facere._diagnostics import Diagnostic
from facere._hash import (
    UnhashableValueError,
    calc_code_text,
    feed,
    feed_value,
    find_closure_values,
    find_read_globals,
    iter_strings,
)
from facere._load import is_project_code
from facere._virtuals import Stores

_FINGERPRINT_FORMAT = b"facere fingerprint 9"
_UNREADABLE_SOURCE = (OSError, LookupError, SyntaxError, ValueError)
# A Python minor release may change what the same code does, and changes its syntax trees.
_PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"
# Joins the parts a fingerprint's digest is taken over, since no name or hex digest holds it.
_SEPARATOR = "\0"
# Types whose values hold no string, so no path, which most rules' values are.
_STRINGLESS = frozenset({int, float, bool, bytes, type(None)})


class Fingerprint(NamedTuple):
    """A rule's fingerprint in parts, each a sha256 hex digest: `code`, of its recipe's syntax trees, the module constants and closure variables it reads, and the code of each store it writes to; `values`, of the argument of each parameter but a fac.Scope, by name in parameter order; and `settings`, those every rule shares, by name: the project's `env`, its `epoch`, and the Python minor version, `python`."""

    code: str
    values: tuple[tuple[str, str], ...]
    settings: tuple[tuple[str, str], ...]

    def to_parts(self) -> tuple[tuple[str, str], ...]:
        """Return each part by name, as the state keeps them: `code`, each value, then each setting, so a parameter may share a setting's name."""
        return (("code", self.code), *self.values, *self.settings)

    def calc_digest(self) -> str:
        """Return the hex digest of every part, which a rule's record keeps as its fingerprint."""
        joined = _SEPARATOR.join([item for pair in self.to_parts() for item in pair])
        return hashlib.sha256(_FINGERPRINT_FORMAT + joined.encode()).hexdigest()


class _Function(NamedTuple):
    """What a rule's fingerprint takes from its recipe's function alone: the hex digest of its code, or None where it can't be hashed, and its parameters' names in order."""

    code: str | None
    parameters: tuple[str, ...]


def find_changed_values(
    recorded: Sequence[tuple[str, str]] | None, current: Fingerprint
) -> tuple[str, ...] | None:
    """Return the name of each value and setting whose part of `current` differs from the `recorded` parts, as to_parts gives them, values first in parameter order, then settings. Return None where the code differs or nothing is recorded, since a recipe's code decides what its values mean."""
    if recorded is None or recorded[0] != ("code", current.code):
        return None
    # By position, since a parameter may share a setting's name.
    settings_start = len(recorded) - len(current.settings)
    recorded_values = dict(recorded[1:settings_start])
    changed = [name for name, digest in current.values if recorded_values.get(name) != digest]
    changed.extend(
        name
        for (name, digest), old in zip(current.settings, recorded[settings_start:], strict=True)
        if (name, digest) != old
    )
    return tuple(changed)


def hash_store_codes(
    context: Context,
    stores: Stores,
    users: dict[str, Definition],
    trees: dict[str, ast.Module],
    errors: list[Diagnostic],
) -> dict[str, str]:
    """Return the digest of the syntax trees of each store class's methods, by store id, leaving out the code they call and their class's module, as a recipe's fingerprint does."""
    by_class: dict[type, str | None] = {}
    codes = {}
    for store_id, objects in stores.objects.items():
        if store_id not in users:
            continue
        cls = type(objects[0])
        if cls not in by_class:
            by_class[cls] = _hash_store_class(context, cls, trees, users[store_id], errors)
        code = by_class[cls]
        if code is not None:
            codes[store_id] = code
    return codes


def _hash_store_class(
    context: Context,
    cls: type,
    trees: dict[str, ast.Module],
    user: Definition,
    errors: list[Diagnostic],
) -> str | None:
    digest = hashlib.sha256(_FINGERPRINT_FORMAT)
    for klass in cls.__mro__:
        for name, attribute in vars(klass).items():
            fn = attribute
            if isinstance(attribute, staticmethod | classmethod):
                fn = attribute.__func__
            elif isinstance(attribute, property):
                fn = attribute.fget
            if not isinstance(fn, types.FunctionType) or not is_project_code(context, fn):
                continue
            feed(digest, b"method", f"{klass.__qualname__}.{name}".encode())
            try:
                feed(digest, b"code", calc_code_text(fn, trees).encode())
            except _UNREADABLE_SOURCE as error:
                message = f"store class {cls.__qualname__} has a method {klass.__qualname__}.{name} with no source Facere can read, which the fingerprint of each rule writing to it needs: {error}"
                errors.append(diagnose(user, message))
                return None
    return digest.hexdigest()


def hash_fingerprints(
    context: Context,
    definitions: tuple[Definition, ...],
    output_keys: Container[str],
    stores: Stores,
    store_codes: dict[str, str],
    trees: dict[str, ast.Module],
    errors: list[Diagnostic],
) -> dict[Definition, Fingerprint]:
    """Return each rule's fingerprint of what collection knows: its code, values, and paths, the code of the store of each virtual output it writes, the project's variables, and its epoch. A task records nothing, so neither hashes nor checks its values."""
    functions: dict[Callable[..., object], _Function] = {}
    fingerprints: dict[Definition, Fingerprint] = {}
    settings = _hash_settings(context.settings)
    # Shared by the rules of one function, whose each= may give it thousands.
    headers: dict[tuple[str, str], hashlib._Hash] = {}
    codes: dict[tuple[str, tuple[str, ...]], str] = {}
    for definition in definitions:
        if definition.is_task:
            continue
        if definition.fn not in functions:
            functions[definition.fn] = _hash_function(
                context, definition, output_keys, trees, errors
            )
        function = functions[definition.fn]
        values, problems = _hash_values(context, definition, function, output_keys, trees, headers)
        if problems:
            errors.extend(
                diagnose(definition, f"{definition.label} {problem}") for problem in problems
            )
        if function.code is None or problems:
            continue
        written = tuple(sorted({stores.entries[key][0] for key in definition.virtual_outputs}))
        code = codes.get((function.code, written))
        if code is None:
            code = codes[function.code, written] = _hash_code(function.code, written, store_codes)
        fingerprints[definition] = Fingerprint(code, values, settings)
    return fingerprints


def _hash_settings(settings: Settings) -> tuple[tuple[str, str], ...]:
    """Return the parts every rule's fingerprint shares, by name: the variables fac.env sets, the epoch, and the Python minor version."""
    texts = {
        "env": repr(sorted(settings.env.items())),
        "epoch": str(settings.epoch),
        "python": _PYTHON_VERSION,
    }
    hashed = []
    for name, text in texts.items():
        digest = hashlib.sha256(_FINGERPRINT_FORMAT)
        feed(digest, name.encode(), text.encode())
        hashed.append((name, digest.hexdigest()))
    return tuple(hashed)


def _hash_code(function_code: str, written: tuple[str, ...], store_codes: dict[str, str]) -> str:
    """Return the code part of the fingerprint of a rule whose function's code digests to `function_code`: that, joined by the code of each store it writes to, by id in `written`, sorted."""
    if not written:
        return function_code
    digest = hashlib.sha256(_FINGERPRINT_FORMAT)
    feed(digest, b"function", function_code.encode())
    for store_id in written:
        feed(digest, b"store", store_codes.get(store_id, "").encode())
    return digest.hexdigest()


def _hash_values(
    context: Context,
    definition: Definition,
    function: _Function,
    output_keys: Container[str],
    trees: dict[str, ast.Module],
    headers: dict[tuple[str, str], hashlib._Hash],
) -> tuple[tuple[tuple[str, str], ...], list[str]]:
    """Return the digest of the argument of each parameter of `definition` that joins its fingerprint, by name in parameter order, and what's wrong with them. `headers` keeps the digest of each kind of parameter and name, fed nothing more, for every rule to copy."""
    kinds = (
        ("parameter", definition.values, output_keys),
        ("text parameter", definition.text_values, None),
        ("path parameter", definition.path_values, None),
    )
    hashed = []
    problems = []
    for name in function.parameters:
        for kind, values, keys in kinds:
            if name not in values:
                continue
            header = headers.get((kind, name))
            if header is None:
                header = headers[kind, name] = hashlib.sha256(_FINGERPRINT_FORMAT)
                feed(header, kind.encode(), name.encode())
            digest = header.copy()
            lambdas: list[types.FunctionType] = []
            problem = _feed_value(context, digest, kind, name, values[name], keys, lambdas)
            if problem is not None:
                problems.append(problem)
            if lambdas:
                problems.extend(_feed_lambdas(context, digest, lambdas, trees))
            hashed.append((name, digest.hexdigest()))
    return tuple(hashed), problems


def _hash_function(
    context: Context,
    definition: Definition,
    output_keys: Container[str],
    trees: dict[str, ast.Module],
    errors: list[Diagnostic],
) -> _Function:
    """Return the digest of the code of a rule's recipe and of the function it wraps through `__wrapped__`, which the user decorated, and of what each reads: module constants, a shared module's attributes, and closure variables. Their defaults are the rule's parameters, so join the fingerprint as its values."""
    fn = definition.fn
    assert isinstance(fn, types.FunctionType)
    parameters = tuple(inspect.signature(fn).parameters)
    digest = hashlib.sha256(_FINGERPRINT_FORMAT)
    problems = []
    lambdas: list[types.FunctionType] = []

    def follow(module: types.ModuleType) -> bool:
        return is_project_code(context, module)

    for code in _find_recipe_code(fn):
        try:
            feed(digest, b"code", calc_code_text(code, trees).encode())
        except _UNREADABLE_SOURCE as error:
            reach = "has" if code is fn else f"wraps {code.__qualname__}, which has"
            problems.append(
                f"{reach} no source Facere can read, which a rule's fingerprint needs: {error}"
            )
        suffix = "" if code is fn else f" through {code.__qualname__}"
        for kind, values in (
            ("global", find_read_globals(code, follow)),
            ("closure variable", find_closure_values(code)),
        ):
            named = {f"{name}{suffix}": value for name, value in values.items()}
            problems.extend(_feed_values(context, digest, kind, named, output_keys, lambdas))
    problems.extend(_feed_lambdas(context, digest, lambdas, trees))
    errors.extend(diagnose(definition, f"function {fn.__name__} {problem}") for problem in problems)
    return _Function(None if problems else digest.hexdigest(), parameters)


def _find_recipe_code(fn: types.FunctionType) -> list[types.FunctionType]:
    """Return `fn` and, where a decorator wrapped it, the function it wraps through `__wrapped__`."""
    unwrapped = inspect.unwrap(fn)
    if unwrapped is fn or not isinstance(unwrapped, types.FunctionType):
        return [fn]
    return [fn, unwrapped]


def _feed_lambdas(
    context: Context,
    digest: hashlib._Hash,
    lambdas: list[types.FunctionType],
    trees: dict[str, ast.Module],
) -> list[str]:
    """Feed `digest` the syntax tree of the module defining each of the project's `lambdas`, which no name finds, returning what's wrong with them."""
    problems = []
    for fn in dict.fromkeys(lambdas):
        if not is_project_code(context, fn):
            continue
        try:
            feed(digest, b"lambda", calc_code_text(fn, trees).encode())
        except _UNREADABLE_SOURCE as error:
            problems.append(
                f"reads a lambda, whose module has no source Facere can read, which a rule's fingerprint needs: {error}"
            )
    return problems


def _feed_values(
    context: Context,
    digest: hashlib._Hash,
    kind: str,
    values: dict[str, object],
    output_keys: Container[str] | None,
    lambdas: list[types.FunctionType],
) -> list[str]:
    """Feed `values` to `digest`, each after its `kind` and name, adding the lambdas they hold to `lambdas`, and return what's wrong with them, checking paths unless `output_keys` is None."""
    problems = []
    for name, value in values.items():
        feed(digest, kind.encode(), name.encode())
        problem = _feed_value(context, digest, kind, name, value, output_keys, lambdas)
        if problem is not None:
            problems.append(problem)
    return problems


def _feed_value(
    context: Context,
    digest: hashlib._Hash,
    kind: str,
    name: str,
    value: object,
    output_keys: Container[str] | None,
    lambdas: list[types.FunctionType],
) -> str | None:
    """Feed `value`, of the `kind` of parameter or global named `name`, to `digest`, adding the lambdas it holds to `lambdas`, and return what's wrong with it, checking paths unless `output_keys` is None."""
    try:
        lambdas.extend(feed_value(digest, value))
    except UnhashableValueError as error:
        return f"reads {kind} {name}, of type {error.type_name}, which Facere can't hash, since {error.reason}"
    if output_keys is None or type(value) in _STRINGLESS:
        return None
    if isinstance(value, types.ModuleType | types.FunctionType | type):
        return None
    path = next(
        (text for text in iter_strings(value) if _is_path(context, text, output_keys)), None
    )
    if path is None:
        return None
    if kind == "parameter":
        return f"reads parameter {name}, which names the path {path} unannotated"
    return f"reads {kind} {name}, which names the path {path}"


def _is_path(context: Context, text: str, output_keys: Container[str]) -> bool:
    if not text or "\0" in text:
        return False
    if calc_path_key(posixpath.normpath(text)) in output_keys:
        return True
    path = os.path.abspath(os.path.join(context.root, text))
    is_project_path = find_project_path(context.root, context.out_dir, path) is not None
    return is_project_path and os.path.isfile(path)

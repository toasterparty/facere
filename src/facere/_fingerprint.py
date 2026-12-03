"""Fingerprints: the digest of what collection knows of each rule, its code, values, and paths, the code of each store it writes to, the project's variables, and its epoch."""

from __future__ import annotations

import ast
import hashlib
import inspect
import os
import posixpath
import sys
import types
from collections.abc import Callable, Container

from facere._context import Context, calc_path_key, find_project_path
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

_FINGERPRINT_FORMAT = b"facere fingerprint 8"
_UNREADABLE_SOURCE = (OSError, LookupError, SyntaxError, ValueError)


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
) -> dict[Definition, bytes]:
    """Return each rule's fingerprint of what collection knows: its code, values, and paths, the code of the store of each virtual output it writes, the project's variables, and its epoch. A task records nothing, so neither hashes nor checks its values."""
    function_digests: dict[Callable[..., object], hashlib._Hash | None] = {}
    digests: dict[Definition, bytes] = {}
    settings = context.settings
    env = repr(sorted(settings.env.items())).encode()
    for definition in definitions:
        if definition.is_task:
            continue
        if definition.fn not in function_digests:
            function_digests[definition.fn] = _hash_function(
                context, definition, output_keys, trees, errors
            )
        function_digest = function_digests[definition.fn]
        digest = function_digest.copy() if function_digest is not None else hashlib.sha256()
        feed(digest, b"env", env)
        feed(digest, b"epoch", str(settings.epoch).encode())
        written = {stores.entries[key][0] for key in definition.virtual_outputs}
        for store_id in sorted(written):
            feed(digest, b"store", store_codes.get(store_id, "").encode())
        problems = []
        lambdas: list[types.FunctionType] = []
        for kind, values, keys in (
            ("parameter", definition.values, output_keys),
            ("text parameter", definition.text_values, None),
            ("path parameter", definition.path_values, None),
        ):
            problems.extend(_feed_values(context, digest, kind, values, keys, lambdas))
        problems.extend(_feed_lambdas(context, digest, lambdas, trees))
        errors.extend(diagnose(definition, f"{definition.label} {problem}") for problem in problems)
        if function_digest is not None and not problems:
            digests[definition] = digest.digest()
    return digests


def _hash_function(
    context: Context,
    definition: Definition,
    output_keys: Container[str],
    trees: dict[str, ast.Module],
    errors: list[Diagnostic],
) -> hashlib._Hash | None:
    """Return a digest of the code of a rule's recipe and of the function it wraps through `__wrapped__`, which the user decorated, and of what each reads: module constants, a shared module's attributes, and closure variables. Their defaults are the rule's parameters, so join the fingerprint as its values."""
    fn = definition.fn
    assert isinstance(fn, types.FunctionType)
    digest = hashlib.sha256(_FINGERPRINT_FORMAT)
    # A Python minor release may change what the same code does, and changes its syntax trees.
    feed(digest, b"python", f"{sys.version_info.major}.{sys.version_info.minor}".encode())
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
    return None if problems else digest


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
    """Feed `values` to `digest`, adding the lambdas they hold to `lambdas`, and return what's wrong with them, checking paths unless `output_keys` is None."""
    problems = []
    for name, value in values.items():
        feed(digest, kind.encode(), name.encode())
        try:
            lambdas.extend(feed_value(digest, value))
        except UnhashableValueError as error:
            problems.append(
                f"reads {kind} {name}, of type {error.type_name}, which Facere can't hash, since {error.reason}"
            )
            continue
        if output_keys is None or isinstance(value, types.ModuleType | types.FunctionType | type):
            continue
        path = next(
            (text for text in iter_strings(value) if _is_path(context, text, output_keys)), None
        )
        if path is None:
            continue
        if kind == "parameter":
            problems.append(f"reads parameter {name}, which names the path {path} unannotated")
        else:
            problems.append(f"reads {kind} {name}, which names the path {path}")
    return problems


def _is_path(context: Context, text: str, output_keys: Container[str]) -> bool:
    if not text or "\0" in text:
        return False
    if calc_path_key(posixpath.normpath(text)) in output_keys:
        return True
    path = os.path.abspath(os.path.join(context.root, text))
    is_project_path = find_project_path(context.root, context.out_dir, path) is not None
    return is_project_path and os.path.isfile(path)

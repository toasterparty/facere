"""Virtual outputs and virtual sources as collection identifies them, how messages show them, and what a build needs of each and of each store."""

from __future__ import annotations

import hashlib
import typing
from collections.abc import Callable
from typing import NamedTuple

from facere._api import FileStore, Virtual
from facere._context import Location, calc_path_key, normalize
from facere._frozen import Frozen
from facere._hash import UnhashableValueError, calc_type_name, calc_value_digest, feed, feed_value

_STORE_METHODS = ("stamp", "read", "update")


class VirtualError(Exception):
    """A fac.Virtual whose store, signature function, or key Facere can't hash, described as what a parameter holds."""


class DeclaredStore(Frozen):
    """A store holding a virtual output some rule declares.

    `id` digests its identity: a FileStore's `path`, as normalize returns it, else its class and attributes. `name` is how messages show it, `attributes` digests what its attributes held as collection ended, and `location` is the first rule declaring one of its virtual outputs.
    """

    __slots__ = ("attributes", "id", "location", "name", "path", "value")
    id: str
    value: object
    path: str | None
    name: str
    attributes: str
    location: Location

    def __init__(
        self,
        id: str,
        value: object,
        path: str | None,
        name: str,
        attributes: str,
        location: Location,
    ) -> None:
        object.__setattr__(self, "id", id)
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "path", path)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "attributes", attributes)
        object.__setattr__(self, "location", location)


class VirtualEntry(NamedTuple):
    """A virtual output by engine key: its store's id, its key, and how messages show it."""

    store: str
    key: object
    text: str


class SourceEntry(NamedTuple):
    """A virtual source by engine key: its key, its signature function, and how messages show it."""

    key: object
    fingerprint: Callable[[typing.Any], object]
    text: str


class Stores:
    """The stores, virtual outputs, and virtual sources the definitions name, as collection meets them.

    `objects` holds the distinct store objects of each identity, by store id, `paths` each FileStore's path, by store id, `entries` each virtual output's store id and fac.Virtual, by engine key, and `sources` each virtual source's fac.Virtual, by engine key.
    """

    def __init__(self, root: str) -> None:
        self._root = root
        self._ids: dict[int, str] = {}
        self.objects: dict[str, list[object]] = {}
        self.paths: dict[str, str] = {}
        self.entries: dict[str, tuple[str, Virtual]] = {}
        self.sources: dict[str, Virtual] = {}

    def add(self, virtual: Virtual) -> str:
        """Return the engine key of the virtual output or virtual source `virtual`, which stays the same across invocations and never equals a path as normalize returns one, since it ends in `/`. Raises VirtualError where Facere can't hash its store, signature function, or key."""
        if virtual.store is None:
            return self._add_source(virtual)
        store = virtual.store
        store_id = self._ids.get(id(store))
        if store_id is None:
            store_id, path = self._identify(store)
            self._ids[id(store)] = store_id
            self.objects.setdefault(store_id, []).append(store)
            if path is not None:
                self.paths[store_id] = path
        engine_key = f"virtual:{_calc_identity(store_id, virtual.key)}/"
        self.entries.setdefault(engine_key, (store_id, virtual))
        return engine_key

    def _add_source(self, virtual: Virtual) -> str:
        """Return the engine key of the virtual source `virtual`, identified by its key and its signature function's qualified name, so the function's code stays out of it."""
        try:
            function_digest = calc_value_digest(virtual.fingerprint)
        except UnhashableValueError as error:
            raise VirtualError(
                f"a fac.Virtual whose fingerprint, of type {calc_type_name(virtual.fingerprint)}, Facere can't hash, since {error.reason}"
            ) from None
        engine_key = f"source:{_calc_identity(function_digest, virtual.key)}/"
        self.sources.setdefault(engine_key, virtual)
        return engine_key

    def calc_file_stores(self) -> dict[str, str]:
        """Return the id of each FileStore by the path key of its file."""
        return {calc_path_key(path): store_id for store_id, path in self.paths.items()}

    def show(self, engine_key: str, writer: str | None) -> str:
        """Return how messages show a virtual output: its FileStore's path, or else the name of the rule `writer` writing it, followed by its key in brackets, and where neither names it, the fac.Virtual. A virtual source shows as its key."""
        source = self.sources.get(engine_key)
        if source is not None:
            return _show_key(source.key)
        store_id, virtual = self.entries[engine_key]
        prefix = self.paths.get(store_id, writer)
        if prefix is None:
            return repr(virtual)
        return f"{prefix}[{_show_key(virtual.key)}]"

    def _identify(self, store: object) -> tuple[str, str | None]:
        digest = hashlib.sha256()
        if isinstance(store, FileStore):
            path = getattr(store, "path", None)
            if not isinstance(path, str) or not path:
                raise VirtualError(
                    f"a fac.Virtual whose store, a FileStore, has the path {path!r}, not a path relative to the root"
                )
            normalized = normalize(path, self._root)
            feed(digest, b"file", normalized.encode())
            return digest.hexdigest(), normalized
        missing = [name for name in _STORE_METHODS if not callable(getattr(store, name, None))]
        if missing:
            raise VirtualError(
                f"a fac.Virtual whose store, of type {calc_type_name(store)}, has no {missing[0]} method, though a store other than a FileStore has stamp, read, and update"
            )
        try:
            feed(digest, b"store", b"")
            feed_value(digest, store)
        except UnhashableValueError as error:
            raise VirtualError(
                f"a fac.Virtual whose store, of type {calc_type_name(store)}, Facere can't hash, since {error.reason}"
            ) from None
        return digest.hexdigest(), None


def find_shown(text: str, root: str) -> str | None:
    """Return how messages show the virtual output that `text` names, as a target does, such as `build/rows.txt[7]` or `page[about]`, with any spelling of a FileStore's path, or None where `text` ends in no key in brackets."""
    if not text.endswith("]") or "[" not in text:
        return None
    prefix, _, key = text[:-1].rpartition("[")
    if "/" in prefix:
        prefix = normalize(prefix, root)
    return f"{prefix}[{key}]"


def _calc_identity(owner: str, key: object) -> str:
    """Return 32 hex digits identifying `key` within `owner`, the digest of a store's identity or of a signature function. Raises VirtualError where Facere can't hash `key`."""
    try:
        hash(key)
        key_digest = calc_value_digest(key)
    except TypeError:
        raise VirtualError(
            f"a fac.Virtual whose key, of type {calc_type_name(key)}, can't be a dict's key"
        ) from None
    except UnhashableValueError as error:
        raise VirtualError(
            f"a fac.Virtual whose key, of type {calc_type_name(key)}, Facere can't hash, since {error.reason}"
        ) from None
    return hashlib.sha256(f"{owner}{key_digest}".encode()).hexdigest()[:32]


def _show_key(key: object) -> str:
    return key if isinstance(key, str) else repr(key)

"""Stores as a batch of a build meets them: what each virtual output holds, and writing what recipes set, calling one store's methods at a time. Also the signatures of virtual sources."""

import os
import threading
import typing
from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from typing import Any, NamedTuple

from facere._api import FileStore, Store
from facere._cache import HashCache, Look
from facere._hash import UnhashableValueError, calc_value_digest
from facere._state import Record, StoreRecord
from facere._virtuals import DeclaredStore, SourceEntry, VirtualEntry

# The stamp of a FileStore whose file is missing, which holds no virtual outputs.
_ABSENT_FILE = "-"

_Call = Callable[[str, Callable[[], object]], object]


class StoreError(Exception):
    """A store's `method` failed, for `reason`, raising `error` where it raised."""

    def __init__(
        self,
        store: DeclaredStore,
        method: str,
        reason: str,
        error: BaseException | None = None,
    ) -> None:
        super().__init__(f"store {store.name}: {method} {reason}")
        self.store = store
        self.method = method
        self.reason = reason
        self.error = error


class SignatureError(Exception):
    """A virtual source's signature function failed, for `reason`, raising `error` where it raised."""

    def __init__(self, reason: str, error: BaseException | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.error = error


class Signatures:
    """The signature of each virtual source an invocation needs, taken at most once, and whether a failure printed the exception of one that raised."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # The digest of each signature by engine key, or how its function failed.
        self._signed: dict[str, str | SignatureError] = {}
        self._shown: set[str] = set()

    def fetch_digest(self, key: str, source: SourceEntry) -> str | None:
        """Return the digest of the signature of the virtual source `source`, by engine key `key`, as this invocation first took it, or None where its function failed."""
        with self._lock:
            signed = self._signed.get(key)
        if signed is None:
            try:
                signed = _fetch_signature_digest(source)
            except SignatureError as error:
                signed = error
            with self._lock:
                self._signed[key] = signed
        return signed if isinstance(signed, str) else None

    def find_failure(self, key: str) -> SignatureError | None:
        """Return how the signature of the virtual source `key` failed, or None where it didn't, or wasn't taken."""
        with self._lock:
            signed = self._signed.get(key)
        return signed if isinstance(signed, SignatureError) else None

    def add_shown(self, key: str) -> bool:
        """Note that a failure printed the exception of the signature of `key`, and return whether none had before."""
        with self._lock:
            is_first = key not in self._shown
            self._shown.add(key)
        return is_first


def _fetch_signature_digest(source: SourceEntry) -> str:
    """Return the digest of what the signature function of the virtual source `source` returns for its key. Raises SignatureError."""
    try:
        signature = source.fingerprint(source.key)
    except Exception as error:  # noqa: BLE001 - a signature function is the project's own
        raise SignatureError(f"raised {type(error).__name__}", error) from error
    try:
        return calc_value_digest(signature)
    except UnhashableValueError as error:
        raise SignatureError(
            f"returned a value of type {error.type_name}, which Facere can't hash, since {error.reason}"
        ) from None


class Flushed(NamedTuple):
    """What a flush came to: the failure of each store that failed, the steps of the rules writing to a store that failed, the record of each other rule whose every store took its values, by its key, and what each store flushed now holds, by store id."""

    failures: list[StoreError]
    failed: list[int]
    records: list[tuple[tuple[str, ...], Record]]
    stores: dict[str, StoreRecord]


class _Held(NamedTuple):
    """A rule whose values await a flush: its virtual outputs, its record's key, the record to save once every store it writes to took its values, if any, and the stores still to flush."""

    outputs: tuple[str, ...]
    key: tuple[str, ...]
    record: Record | None
    pending: frozenset[str]


class StoreBatch:
    """The stores whose virtual outputs the rules of one batch of a build declare: the values the batch's recipes set, and a session per store, which writes them on a flush.

    A rule's values are added once its recipe succeeds, and held for a flush once its rule is recorded. Call `flush` one flush at a time.
    """

    def __init__(
        self,
        stores: Mapping[str, DeclaredStore],
        virtuals: Mapping[str, VirtualEntry],
        recorded: Mapping[str, StoreRecord],
        cache: HashCache,
        calling_cb: Callable[[bool], None],
    ) -> None:
        entries: dict[str, dict[str, VirtualEntry]] = {store: {} for store in stores}
        for key, entry in virtuals.items():
            entries[entry.store][key] = entry
        self._virtuals = virtuals
        self._sessions = {
            store_id: _StoreSession(
                store, entries[store_id], recorded.get(store_id), cache, calling_cb
            )
            for store_id, store in stores.items()
        }
        self._lock = threading.Lock()
        # The value and digest of each virtual output a recipe set, by engine key, until the batch ends.
        self._written: dict[str, tuple[object, str]] = {}
        self._held: dict[int, _Held] = {}
        # The stores whose flush failed, whose rules stay unrecorded.
        self._failed: set[str] = set()

    def need(self, keys: Iterable[str]) -> None:
        """Have every read of a store ask for its virtual outputs among `keys`, which the batch's rules declare."""
        needed: dict[str, dict[str, None]] = {store: {} for store in self._sessions}
        for key in keys:
            needed[self._virtuals[key].store][key] = None
        for store, store_keys in needed.items():
            self._sessions[store].need(list(store_keys))

    def add_values(self, values: Mapping[str, tuple[object, str]]) -> None:
        """Keep the value and digest of each virtual output a recipe that succeeded set, by engine key."""
        with self._lock:
            self._written.update(values)

    def remove_values(self, keys: Iterable[str]) -> None:
        """Drop the values of the virtual outputs `keys` of a rule that failed."""
        with self._lock:
            for key in keys:
                self._written.pop(key, None)

    def is_written(self, key: str) -> bool:
        with self._lock:
            return key in self._written

    def hold(
        self, step: int, outputs: Iterable[str], key: tuple[str, ...], record: Record | None
    ) -> None:
        """Hold the values of the rule at `step`, which outputs the virtual outputs `outputs`, for a flush, and its `record`, if any, to save under `key` once every store it writes to took them."""
        outputs = tuple(outputs)
        stores = frozenset(self._virtuals[output].store for output in outputs)
        with self._lock:
            self._held[step] = _Held(outputs, key, record, stores)

    def fetch_digests(self, keys: list[str], written: AbstractSet[str]) -> dict[str, str | None]:
        """Return the digest of each virtual output of `keys`: for one in `written`, whose rule's recipe set it in this batch, as set, else as its store holds it. Raises StoreError."""
        digests: dict[str, str | None] = {}
        by_store: dict[str, list[str]] = {}
        with self._lock:
            for key in keys:
                if key in written:
                    value = self._written.get(key)
                    digests[key] = None if value is None else value[1]
                else:
                    by_store.setdefault(self._virtuals[key].store, []).append(key)
        for store, store_keys in by_store.items():
            digests.update(self._sessions[store].fetch_digests(store_keys))
        return digests

    def check_digests(self, keys: Iterable[str]) -> dict[str, str | None]:
        """Return the digest of each virtual output of `keys` as its store holds it now, None where it holds none, leaving what the batch learned. Takes each store's stamp once, store by store in definition order, and calls no store where `keys` is empty. Raises StoreError."""
        by_store: dict[str, list[str]] = {}
        for key in keys:
            by_store.setdefault(self._virtuals[key].store, []).append(key)
        digests: dict[str, str | None] = {}
        for store, session in self._sessions.items():
            if store in by_store:
                digests.update(session.check_digests(by_store[store]))
        return digests

    def read(self, key: str) -> object:
        """Return the value of the virtual output `key`: as its rule's recipe set it in this batch, else as its store holds it. Raises StoreError, and LookupError where the store holds none."""
        with self._lock:
            written = self._written.get(key)
        if written is not None:
            return written[0]
        return self._sessions[self._virtuals[key].store].fetch_value(key)

    def find_moved(self, keys: Iterable[str]) -> list[str]:
        """Return those of `keys`, a rule's virtual inputs, that a read in this batch returned with a digest other than the engine was told, as where the store changed after its stamp vouched for the recorded digest, though it may change back before the next invocation."""
        virtuals = self._virtuals
        return [
            key
            for key in keys
            if key in virtuals and self._sessions[virtuals[key].store].is_moved(key)
        ]

    def flush(self, stores: AbstractSet[str] | None = None) -> Flushed:
        """Write the values held for `stores`, or for every store where None, store by store in definition order, rule by rule within each, and return what came of it."""
        due = []
        changes: dict[str, dict[str, tuple[object, str]]] = {}
        with self._lock:
            for step, held in sorted(self._held.items()):
                flushing = held.pending if stores is None else held.pending & stores
                if not flushing:
                    continue
                due.append(step)
                for output in held.outputs:
                    store = self._virtuals[output].store
                    if store in flushing:
                        changes.setdefault(store, {})[output] = self._written[output]
        if stores is not None and not changes:
            return Flushed([], [], [], {})
        failures = []
        for store, store_changes in changes.items():
            try:
                self._sessions[store].flush(store_changes)
            except StoreError as error:
                failures.append(error)
                self._failed.add(store)
        failed = []
        records = []
        with self._lock:
            for step in due:
                held = self._held[step]
                is_failed = not self._failed.isdisjoint(
                    self._virtuals[output].store for output in held.outputs
                )
                if is_failed:
                    failed.append(step)
                left = held.pending - changes.keys()
                if left:
                    self._held[step] = held._replace(pending=left)
                    continue
                del self._held[step]
                if not is_failed and held.record is not None:
                    records.append((held.key, held.record))
        flushed = self._sessions.keys() if stores is None else changes.keys()
        store_records = {}
        for store in flushed:
            store_record = self._sessions[store].build_record()
            if store not in self._failed and store_record is not None:
                store_records[store] = store_record
        return Flushed(failures, failed, records, store_records)


class _StoreSession:
    """One store as one batch sees it, calling the store's methods one at a time under its lock.

    `entries` holds the store's virtual outputs by engine key, in definition order. `recorded` is what the state held of the store.
    """

    def __init__(
        self,
        store: DeclaredStore,
        entries: dict[str, VirtualEntry],
        recorded: StoreRecord | None,
        cache: HashCache,
        calling_cb: Callable[[bool], None],
    ) -> None:
        self._store = store
        self._entries = entries
        self._recorded = recorded
        self._calling_cb = calling_cb
        self._keys_by_value = {entry.key: key for key, entry in entries.items()}
        self._methods = (
            _FileStoreMethods(
                store, store.value, [entry.key for entry in entries.values()], cache, self._call
            )
            if isinstance(store.value, FileStore)
            else _StoreMethods(store, self._call)
        )
        self._lock = threading.Lock()
        # The engine keys the batch's rules declare, which a read asks for.
        self._needed: list[str] = []
        # What the batch learned each virtual output holds, None where the store holds none, and the values read or flushed, each with its digest.
        self._digests: dict[str, str | None] = {}
        self._values: dict[str, tuple[object, str]] = {}
        # The virtual outputs a read returned with a digest other than `_digests` held, which the engine was told.
        self._moved: set[str] = set()
        # The digest of the store's stamp once taken, None where it gave none.
        self._stamp: str | None = None
        self._is_stamped = False

    def need(self, keys: list[str]) -> None:
        with self._lock:
            self._needed = keys

    def fetch_digests(self, keys: Iterable[str]) -> dict[str, str | None]:
        """Return the digest of each virtual output of `keys`, None where the store holds none: as recorded where the stamp matches the record, else as a read returns it. Raises StoreError."""
        with self._lock:
            unknown = [key for key in keys if key not in self._digests]
            if unknown:
                self._learn(unknown)
            return {key: self._digests[key] for key in keys}

    def fetch_value(self, key: str) -> object:
        """Return the value of the virtual output `key`, from memory or else from a read, noting it moved where its digest differs from what the engine was told. Raises StoreError, and LookupError where the store holds none."""
        with self._lock:
            if key not in self._values:
                self._ensure_stamp()
                for read_key, read in self._read([*self._needed, key]).items():
                    self._values.setdefault(read_key, read)
            found = self._values.get(key)
            if found is None:
                raise LookupError(f"{self._entries[key].text} holds no value")
            value, digest = found
            if digest != self._digests.get(key):
                self._moved.add(key)
            return value

    def is_moved(self, key: str) -> bool:
        with self._lock:
            return key in self._moved

    def flush(self, changes: dict[str, tuple[object, str]]) -> None:
        """Write `changes`, the value and digest of each virtual output by engine key, in order, then take the stamp, then read back every virtual output written or needed, failing where one written reads other than written, or one the batch knew changed. Raises StoreError."""
        with self._lock:
            entries = self._entries
            self._methods.update({entries[key].key: value for key, (value, _) in changes.items()})
            self._is_stamped = False
            self._ensure_stamp()
            read = self._read([*self._needed, *changes])
            for key, (_, digest) in changes.items():
                found = read.get(key)
                text = entries[key].text
                if found is None:
                    raise StoreError(self._store, "read", f"left out {text}, which was written")
                if found[1] != digest:
                    reason = f"returned {text}, which differs from what was written"
                    raise StoreError(self._store, "read", reason)
            for key in self._needed:
                if key in changes or key not in self._digests:
                    continue
                found = read.get(key)
                if (None if found is None else found[1]) != self._digests[key]:
                    reason = f"found {entries[key].text} changed, though no rule wrote it"
                    raise StoreError(self._store, "read", reason)
            self._digests.update({key: None for key in self._needed})
            for key, found in read.items():
                self._digests[key] = found[1]
                self._values[key] = found

    def build_record(self) -> StoreRecord | None:
        """Return what the state should hold of the store, or None where the batch took no stamp or learned nothing the state lacks."""
        with self._lock:
            if not self._is_stamped:
                return None
            digests = {key: digest or "" for key, digest in self._digests.items()}
            record = StoreRecord(self._stamp or "", digests)
        return None if record == self._recorded else record

    def check_digests(self, keys: list[str]) -> dict[str, str | None]:
        """Return the digest of each virtual output of `keys` as the store holds it now, None where it holds none: as the batch learned or the state recorded where the stamp vouches for it, else as a read returns it. Leaves what the batch learned. Raises StoreError."""
        with self._lock:
            vouched = self._find_vouched(self._methods.fetch_stamp(Look.CHECK))
            if all(key in vouched for key in keys):
                return {key: vouched[key] for key in keys}
            read = self._read(keys)
        return {key: None if key not in read else read[key][1] for key in keys}

    def _find_vouched(self, stamp: str | None) -> dict[str, str | None]:
        """Return the digest of each virtual output that `stamp`, the store's stamp, vouches for, None where the store holds none: what the state recorded where it is the stamp recorded, and over that, what the batch learned where it is the stamp the batch took. A None stamp vouches for nothing."""
        vouched: dict[str, str | None] = {}
        if stamp is None:
            return vouched
        recorded = self._recorded
        if recorded is not None and recorded.stamp == stamp:
            entries = self._entries
            vouched = {
                key: digest or None for key, digest in recorded.digests.items() if key in entries
            }
        if self._is_stamped and self._stamp == stamp:
            vouched.update(self._digests)
        return vouched

    def _learn(self, unknown: list[str]) -> None:
        self._ensure_stamp()
        self._digests = {**self._find_vouched(self._stamp), **self._digests}
        unknown = [key for key in unknown if key not in self._digests]
        if not unknown:
            return
        read = self._read([*self._needed, *unknown])
        for key in [*self._needed, *unknown]:
            found = read.get(key)
            self._digests.setdefault(key, None if found is None else found[1])
        for key, found in read.items():
            self._digests.setdefault(key, found[1])
            self._values.setdefault(key, found)

    def _ensure_stamp(self) -> None:
        if self._is_stamped:
            return
        self._stamp = self._methods.fetch_stamp()
        self._is_stamped = True

    def _read(self, keys: list[str]) -> dict[str, tuple[object, str]]:
        """Return each virtual output that a rule declares among those the store's read returns, asked for each of `keys` once, by engine key, with its value and digest. Call it with the stamp taken."""
        store = self._store
        returned = self._methods.read([self._entries[key].key for key in dict.fromkeys(keys)])
        if not isinstance(returned, Mapping):
            raise StoreError(
                store, "read", f"returned a {type(returned).__qualname__}, not a mapping"
            )
        read = {}
        for value_key, value in returned.items():
            key = self._find_key(value_key)
            if key is None:
                continue
            try:
                read[key] = (value, calc_value_digest(value))
            except UnhashableValueError as error:
                raise StoreError(
                    store,
                    "read",
                    f"returned {self._entries[key].text} as a value of type {error.type_name}, which Facere can't hash, since {error.reason}",
                ) from None
        return read

    def _find_key(self, value_key: object) -> str | None:
        try:
            return self._keys_by_value.get(value_key)
        except TypeError:
            return None

    def _call(self, method: str, call: Callable[[], object]) -> object:
        """Call one of the store's methods, raising StoreError where it raises or changes an attribute of the store."""
        self._calling_cb(True)
        try:
            result = call()
        except Exception as error:  # noqa: BLE001 - a store's code is the project's own
            raise StoreError(
                self._store, method, f"raised {type(error).__name__}", error
            ) from error
        finally:
            self._calling_cb(False)
        try:
            attributes = calc_value_digest(self._store.value)
        except UnhashableValueError:
            attributes = None
        if attributes != self._store.attributes:
            raise StoreError(self._store, method, "changed an attribute of the store")
        return result


class _StoreMethods:
    """A store other than a FileStore, whose methods are those of fac.Store, which collection found by their names."""

    def __init__(self, store: DeclaredStore, call: _Call) -> None:
        self._declared = store
        self._store = typing.cast("Store[object, object]", store.value)
        self._call = call

    def fetch_stamp(self, look: Look = Look.AGAIN) -> str | None:
        """Return the digest of what the store's stamp returns, None where it returns None. `look` matters only to a FileStore's hash cache. Raises StoreError."""
        stamp = self._call("stamp", self._store.stamp)
        try:
            return None if stamp is None else calc_value_digest(stamp)
        except UnhashableValueError as error:
            raise StoreError(
                self._declared,
                "stamp",
                f"returned a value of type {error.type_name}, which Facere can't hash, since {error.reason}",
            ) from None

    def read(self, keys: list[object]) -> object:
        return self._call("read", lambda: self._store.read(keys))

    def update(self, changed: dict[object, object]) -> None:
        self._call("update", lambda: self._store.update(changed))


class _FileStoreMethods:
    """A FileStore, which Facere stamps by its file's hash, and updates by reading the file, then writing every virtual output: first `keys`, those the rules declare, in definition order, then the rest in the order its read returned them."""

    def __init__(
        self,
        store: DeclaredStore,
        file_store: FileStore,
        keys: list[object],
        cache: HashCache,
        call: _Call,
    ) -> None:
        assert store.path is not None
        self._path = store.path
        self._file_store = file_store
        self._keys = keys
        self._cache = cache
        self._call = call
        self._is_absent = False
        self._has_written = False

    def fetch_stamp(self, look: Look = Look.AGAIN) -> str:
        """Return the hash of the FileStore's file as the hash cache fetches it with `look`, or `_ABSENT_FILE` where it is missing, after which `read` returns nothing."""
        hashed = self._cache.fetch(self._path, look)
        self._is_absent = hashed is None
        return _ABSENT_FILE if hashed is None else hashed.digest

    def read(self, keys: list[object]) -> object:
        """Return every virtual output the file holds, whatever `keys` asks for, and nothing where the file was missing at the last stamp."""
        return {} if self._is_absent else self._read()

    def update(self, changed: dict[object, object]) -> None:
        current: Mapping[Any, object] = {}
        if os.path.exists(self._path):
            returned = self._read()
            if isinstance(returned, Mapping):
                current = typing.cast("Mapping[Any, object]", returned)
        outputs = {}
        for key in self._keys:
            if key in changed:
                outputs[key] = changed[key]
            elif key in current:
                outputs[key] = current[key]
        for key, value in current.items():
            outputs.setdefault(key, value)
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        self._call("write", lambda: self._file_store.write(outputs))
        self._has_written = True

    def _read(self) -> object:
        """Return what the FileStore's read returns, or nothing where it raises before Facere first writes to it, since a file torn by an interrupted write costs rebuilds, never a stale record."""
        try:
            return self._call("read", self._file_store.read)
        except StoreError:
            if self._has_written:
                raise
            return {}

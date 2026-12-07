"""The state: a record of each rule's last success with its fingerprint's parts, or of the inputs that changed during its last execution, the hash cache, the directory listings, what each store held when last stamped, and what each watch's last cycle observed, kept in a SQLite database in the output directory.

Each table is one blob, a pickle of built-in types by key, so a read takes a few large reads rather than a row per rule. A write appends only the entries it changes to a log, which a read merges in, so a write during a build rewrites no table, and an invocation cut short loses nothing it saved. Fold, at the end of a batch, merges the log into the blobs once it has grown. The database is open only while it is read or written, so a task may delete the output directory on any OS. A database Facere can't read, or a blob or log entry it can't decode, counts as empty, which costs only rebuilds, while one it can't write raises OSError. Writes skip fsync: a write lost to a crash costs a rebuild, since the next invocation re-verifies every output.
"""

import contextlib
import enum
import hashlib
import io
import os
import pickle
import sqlite3
import time
from collections.abc import Callable, Generator, Iterable, Mapping
from itertools import repeat
from operator import itemgetter
from typing import Any, NamedTuple, TypeVar, cast

from facere._cache import DirectoryListing, Entry, HashChanges, ListingChanges
from facere._diagnostics import override
from facere._engine import Trace

_SCHEMA_VERSION = 15
# A blob per table, and the log: one row per table each write changed, holding that table's changed entries.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS blobs (name TEXT PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY, name TEXT NOT NULL, data BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS log_by_name ON log (name, seq);
"""
# Every supported Python reads and writes it alike, unlike marshal, whose format changes between versions.
_PICKLE_PROTOCOL = 5
# A fold rewrites a table's blob once the table's log holds at least 1/_FOLD_RATIO of the blob's bytes, and below that merges the log into one row, so an invocation that changed a few records rewrites no large blob, and the log costs a read little.
_FOLD_RATIO = 8
# The key of a table holding one value.
_SOLE = ""
# How long a watch's observation outlives its last save, so the records of target lists no longer watched don't pile up. A watch still running after that long without a cycle keeps what it loaded, and its next cycle saves it again.
_OBSERVATION_LIFETIME_NS = 30 * 24 * 60 * 60 * 10**9
# Joins a directory's entries, since no file name holds it.
_ENTRY_SEPARATOR = "/"
# Builds a named tuple from a tuple of its fields without calling into Python, several times faster than calling the class for each of thousands.
_new = tuple.__new__
_first = itemgetter(0)
_second = itemgetter(1)

_T = TypeVar("_T")
# A table's entries by key, each value a tuple of built-in types, as the blob and log hold them.
_Raw = dict[Any, Any]
_Parts = dict[tuple[str, ...], tuple[tuple[str, str], ...]]
# What the observed table holds of a watch: its digest, files, dirs, and outputs, then when it was saved.
_Observed = tuple[str, dict[str, str], dict[str, tuple[str, ...] | str], frozenset[str], int]


class Record(NamedTuple):
    """A rule's last success. `trace` pairs each path its rule read and wrote with that path's hash, the inputs its recipe reported as those it found, and `added_names` holds the path key of the file name of each input reported, those outside the root included."""

    trace: Trace
    added_names: tuple[str, ...]


class Unrecorded(NamedTuple):
    """Why a rule has no record though it executed, or had one: `moved`, the inputs that changed while it last executed, and `shadowed_by`, the new file whose name is that of an input its recipe found, where one dropped its record or left it unrecorded."""

    moved: tuple[str, ...]
    shadowed_by: str | None


class StoreRecord(NamedTuple):
    """What a store held when last stamped: the digest of its stamp, `""` where it gave none, and the digest of each virtual output by engine key, `""` where it held none."""

    stamp: str
    digests: dict[str, str]


ABSENT = ""
"""The hash an observation holds of a file that was not there."""


class Observation(NamedTuple):
    """What a cycle of a watch observed: the hash of each file it read as it found it, or ABSENT where none was there, the entries of each directory it listed, as calc_entries gives them, or calc_entries_digest of them, and which of those paths lie in a declared output. Paths are as normalize returns them."""

    files: dict[str, str]
    dirs: dict[str, tuple[str, ...] | str]
    outputs: frozenset[str]


def calc_entries_digest(entries: tuple[str, ...]) -> str:
    """Return what an observation keeps of a directory's `entries` in place of them, which starts with a separator, as no joined entries can."""
    joined = _ENTRY_SEPARATOR.join(entries)
    return _ENTRY_SEPARATOR + hashlib.sha256(joined.encode("utf-8", "surrogateescape")).hexdigest()


class State(NamedTuple):
    """Everything load reads. `moved` holds why each rule left unrecorded by its last execution, or whose record a new file dropped, has no record. `declared` holds the output keys save_declared last saved, or None where it saved none, and `listing` the files save_listing last saved, read only where a record holds a file name a new file could shadow. `stores` holds each store's record by store id."""

    records: dict[tuple[str, ...], Record]
    moved: dict[tuple[str, ...], Unrecorded]
    declared: frozenset[str] | None
    listing: frozenset[str]
    hashes: dict[str, Entry]
    stores: dict[str, StoreRecord]


class _Table(enum.StrEnum):
    """Each table, the name of its blob and of its rows in the log."""

    RECORDS = "records"
    PARTS = "parts"
    MOVED = "moved"
    HASHES = "hashes"
    DIRECTORIES = "directories"
    STORES = "stores"
    LISTING = "listing"
    DECLARED = "declared"
    OBSERVED = "observed"


class _UndecodableError(Exception):
    """A blob or log entry that holds no table's entries."""


class _Unpickler(pickle.Unpickler):
    """Refuses every class and function, so the state decodes to built-in types alone and runs no code, whoever wrote it."""

    @override
    def find_class(self, module: str, name: str) -> Any:  # noqa: ANN401
        raise pickle.UnpicklingError(f"{module}.{name} is not a built-in type")


def calc_key(outputs: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(outputs))


def has_added_names(records: dict[tuple[str, ...], Record]) -> bool:
    """Say whether any record holds a file name a new file could shadow, which alone makes the tree's listing worth keeping."""
    return any(record.added_names for record in records.values())


def load(path: str) -> State:
    """Return the state, or an empty one where it is missing, unreadable, or of another schema."""
    state = _try_read(path, _read)
    return State({}, {}, None, frozenset(), {}, {}) if state is None else state


def load_hashes(path: str) -> dict[str, Entry]:
    """Return the hash cache's entries, as load does."""
    hashes = _try_read(path, _read_hashes)
    return {} if hashes is None else hashes


def load_directories(path: str) -> dict[str, DirectoryListing]:
    """Return the directory listings by directory, as load does."""
    directories = _try_read(path, lambda connection: _read_table(connection, _Table.DIRECTORIES))
    if directories is None:
        return {}
    return dict(
        zip(
            directories,
            map(_new, repeat(DirectoryListing), directories.values()),
            strict=True,
        )
    )


def load_parts(path: str) -> _Parts:
    """Return the parts of each record's fingerprint, by name, by the record's key, as save was given them, or none where the state is missing, unreadable, or of another schema. Only naming why a rule executes needs them, so load leaves them out."""
    parts = _try_read(path, lambda connection: _read_table(connection, _Table.PARTS))
    return {} if parts is None else cast("_Parts", parts)


def save(
    path: str,
    saved: Iterable[tuple[tuple[str, ...], Record, Iterable[tuple[str, str]]]],
    changes: HashChanges,
) -> None:
    """Record the success of the rule outputting each key in `saved`, with its record and the parts of its fingerprint by name, forgetting what save_moved kept of it, and save the hash cache's `changes`, all at once."""
    records = []
    parts = []
    for key, record, record_parts in saved:
        records.append((key, _encode_record(key, record)))
        parts.append((key, tuple(record_parts)))
    with _open(path) as connection:
        _append(connection, _Table.MOVED, [(key, None) for key, _ in records])
        _append(connection, _Table.RECORDS, records)
        _append(connection, _Table.PARTS, parts)
        _append_hashes(connection, changes)


def remove(path: str, keys: list[tuple[str, ...]]) -> None:
    """Forget everything kept of the rules outputting `keys`."""
    if not keys or not os.path.exists(path):
        return
    removed = [(key, None) for key in keys]
    with _open(path) as connection:
        for table in (_Table.RECORDS, _Table.PARTS, _Table.MOVED):
            _append(connection, table, removed)


def save_stores(path: str, records: dict[str, StoreRecord]) -> None:
    """Replace the record of each store in `records`, by store id."""
    if not records:
        return
    with _open(path) as connection:
        _append(
            connection, _Table.STORES, [(store, tuple(record)) for store, record in records.items()]
        )


def remove_stores(path: str, stores: Iterable[str]) -> None:
    """Forget what the state holds of each of `stores`, by store id."""
    removed = [(store, None) for store in stores]
    if not removed or not os.path.exists(path):
        return
    with _open(path) as connection:
        _append(connection, _Table.STORES, removed)


def save_moved(
    path: str, key: tuple[str, ...], unrecorded: Unrecorded, changes: HashChanges
) -> None:
    """Keep why the rule outputting `key`, whose last execution left it unrecorded, has no record, and save the hash cache's `changes`."""
    with _open(path) as connection:
        _append(connection, _Table.MOVED, [(key, tuple(unrecorded))])
        _append_hashes(connection, changes)


def remove_shadowed(path: str, shadowed: Mapping[tuple[str, ...], str]) -> None:
    """Forget the record of the rule outputting each key of `shadowed`, keeping the new file that dropped it, whose name is that of an input its recipe found."""
    if not shadowed or not os.path.exists(path):
        return
    removed = [(key, None) for key in shadowed]
    with _open(path) as connection:
        _append(connection, _Table.RECORDS, removed)
        _append(connection, _Table.PARTS, removed)
        _append(
            connection,
            _Table.MOVED,
            [(key, ((), new_path)) for key, new_path in shadowed.items()],
        )


def save_hashes(path: str, changes: HashChanges) -> None:
    """Save the hash cache's `changes`, unless the state is gone, as after a task deleted the output directory."""
    if not os.path.exists(path) or not (changes.saved or changes.removed):
        return
    with _open(path) as connection:
        _append_hashes(connection, changes)


def save_directories(path: str, changes: ListingChanges) -> None:
    """Save the directory listings' `changes`, unless the state is gone."""
    if not os.path.exists(path) or not (changes.saved or changes.removed):
        return
    with _open(path) as connection:
        _append(
            connection,
            _Table.DIRECTORIES,
            [
                *((directory, None) for directory in changes.removed),
                *((directory, tuple(listing)) for directory, listing in changes.saved.items()),
            ],
        )


def save_listing(path: str, listing: frozenset[str]) -> None:
    """Replace the saved listing, unless the state is gone."""
    _save_sole(path, _Table.LISTING, listing)


def save_declared(path: str, outputs: frozenset[str]) -> None:
    """Replace the saved output keys, unless the state is gone."""
    _save_sole(path, _Table.DECLARED, outputs)


def fold(path: str) -> None:
    """Merge the log of each table into its blob where the log has grown to 1/_FOLD_RATIO of the blob's size, and otherwise into one log row, unless the state is gone, so a read decodes at most one log row per table. A state a blob or log entry of which can't be decoded is emptied, as load already reads it."""
    if not os.path.exists(path):
        return
    with _open(path) as connection:
        logged = {
            name: (rows, size)
            for name, rows, size in connection.execute(
                "SELECT name, count(*), sum(length(data)) FROM log GROUP BY name"
            )
        }
        if not logged:
            return
        try:
            _fold(connection, logged)
        except _UndecodableError:
            connection.execute("DELETE FROM blobs")
            connection.execute("DELETE FROM log")


def load_observation(path: str, targets: str) -> tuple[str, Observation] | None:
    """Return the digest save_observation was given for the watch of `targets` with its observation, or None where none is saved or the state can't be read."""
    saved = _find_observed(path, targets)
    if saved is None:
        return None
    digest, files, dirs, outputs, _ = saved
    return digest, Observation(files, dirs, outputs)


def fetch_observation_digest(path: str, targets: str) -> str | None:
    """Return the digest save_observation was given for the watch of `targets`, or None where none is saved or the state can't be read."""
    saved = _find_observed(path, targets)
    return None if saved is None else saved[0]


def save_observation(path: str, targets: str, digest: str, observation: Observation) -> None:
    """Replace what the watch of `targets` observed, identified by `digest`, creating the state where it is gone, since a watch that built nothing yet still observed what to wait on. Drops the observation of every other watch whose last save is older than _OBSERVATION_LIFETIME_NS."""
    saved_ns = time.time_ns()
    saved = (
        digest,
        dict(sorted(observation.files.items())),
        dict(sorted(observation.dirs.items())),
        observation.outputs,
        saved_ns,
    )
    with _open(path) as connection:
        try:
            observed = _read_table(connection, _Table.OBSERVED)
        except _UndecodableError:
            observed = {}
        expired = [
            (other, None)
            for other, (*_, other_saved_ns) in observed.items()
            if other != targets and other_saved_ns < saved_ns - _OBSERVATION_LIFETIME_NS
        ]
        _append(connection, _Table.OBSERVED, [*expired, (targets, saved)])


def _read(connection: sqlite3.Connection) -> State:
    records = _decode_records(_read_table(connection, _Table.RECORDS))
    moved = _read_table(connection, _Table.MOVED)
    declared = _read_table(connection, _Table.DECLARED).get(_SOLE)
    listing = None
    if has_added_names(records):
        listing = _read_table(connection, _Table.LISTING).get(_SOLE)
    stores = _read_table(connection, _Table.STORES)
    return State(
        records,
        dict(zip(moved, map(_new, repeat(Unrecorded), moved.values()), strict=True)),
        declared,
        listing or frozenset(),
        _read_hashes(connection),
        dict(zip(stores, map(_new, repeat(StoreRecord), stores.values()), strict=True)),
    )


def _read_hashes(connection: sqlite3.Connection) -> dict[str, Entry]:
    hashes = _read_table(connection, _Table.HASHES)
    return dict(zip(hashes, map(_new, repeat(Entry), hashes.values()), strict=True))


def _decode_records(records: _Raw) -> dict[tuple[str, ...], Record]:
    values = records.values()
    traces = map(_new, repeat(Trace), map(_first, values))
    return dict(
        zip(
            records,
            map(_new, repeat(Record), zip(traces, map(_second, values), strict=True)),
            strict=True,
        )
    )


def _encode_record(key: tuple[str, ...], record: Record) -> tuple[Any, ...]:
    """Return what the records table holds of `record`, with its output hashes in the order of `key`, as a rule's key orders its outputs."""
    trace = record.trace
    output_hashes = dict(trace.outputs)
    outputs = tuple((output, output_hashes[output]) for output in key)
    return (trace.digest, trace.inputs, outputs, trace.found), record.added_names


def _read_table(connection: sqlite3.Connection, table: _Table) -> _Raw:
    """Return the entries of `table`, those of its blob with the log merged in. Raises _UndecodableError."""
    row = connection.execute("SELECT rowid FROM blobs WHERE name = ?", (table,)).fetchone()
    entries = {} if row is None else _read_blob(connection, row[0])
    for key, value in _read_log(connection, table).items():
        if value is None:
            entries.pop(key, None)
        else:
            entries[key] = value
    return entries


def _read_log(connection: sqlite3.Connection, table: _Table) -> _Raw:
    """Return the changes the log holds to `table`, the last for each key, None where it drops the key. Raises _UndecodableError."""
    changes = {}
    for (data,) in connection.execute(
        "SELECT data FROM log WHERE name = ? ORDER BY seq", (table,)
    ).fetchall():
        try:
            changes.update(_decode(data, tuple))
        except (TypeError, ValueError) as error:
            raise _UndecodableError from error
    return changes


def _read_blob(connection: sqlite3.Connection, rowid: int) -> _Raw:
    # Reads the blob straight from its pages, a third of the time SELECT takes to copy a large one.
    with connection.blobopen("blobs", "data", rowid, readonly=True) as blob:
        return _decode(blob.read(), dict)


def _decode(data: bytes, kind: type[_T]) -> _T:
    """Return the `kind` that `data` holds. Raises _UndecodableError."""
    try:
        decoded = _Unpickler(io.BytesIO(data)).load()
    except Exception as error:  # Corrupt data can raise nearly anything.
        raise _UndecodableError from error
    if not isinstance(decoded, kind):
        raise _UndecodableError
    return decoded


def _fold(connection: sqlite3.Connection, logged: dict[str, tuple[int, int]]) -> None:
    """Fold the log, given as the rows and bytes `logged` by table. Where it saves a new set of declared outputs, rare but for the first invocation after the state was read as lost, it reads and rewrites every table, so a blob that can't be decoded raises _UndecodableError, rather than leaving every later read to find the state lost. Raises _UndecodableError."""
    blob_sizes = dict(connection.execute("SELECT name, length(data) FROM blobs").fetchall())
    is_checked = _Table.DECLARED in logged
    for table in _Table:
        if table not in logged:
            if is_checked and table in blob_sizes:
                _read_table(connection, table)
            continue
        rows, size = logged[table]
        if is_checked or size * _FOLD_RATIO >= blob_sizes.get(table, 0):
            _write_blob(connection, table, _read_table(connection, table))
            connection.execute("DELETE FROM log WHERE name = ?", (table,))
        elif rows > 1:
            changes = _read_log(connection, table)
            connection.execute("DELETE FROM log WHERE name = ?", (table,))
            _append(connection, table, list(changes.items()))


def _write_blob(connection: sqlite3.Connection, table: _Table, entries: _Raw) -> None:
    if not entries:
        connection.execute("DELETE FROM blobs WHERE name = ?", (table,))
        return
    if table is _Table.RECORDS:
        entries = _share_records(entries)
    elif table is _Table.PARTS:
        entries = _share_parts(entries)
    data = pickle.dumps(entries, _PICKLE_PROTOCOL)
    connection.execute("INSERT OR REPLACE INTO blobs (name, data) VALUES (?, ?)", (table, data))


def _share_records(records: _Raw) -> _Raw:
    """Return `records` with each pair of a path and its hash, such as a header many rules found, and each file name, as one object however many records hold it, which pickle then writes once, so a read builds it once."""
    shared_pairs: dict[tuple[str, str], tuple[str, str]] = {}
    share_pair = shared_pairs.setdefault
    shared_names: dict[str, str] = {}
    share_name = shared_names.setdefault

    def share_pairs(pairs: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
        return tuple([share_pair(pair, pair) for pair in pairs])

    return {
        key: (
            (digest, share_pairs(inputs), share_pairs(outputs), share_pairs(found)),
            tuple([share_name(name, name) for name in names]),
        )
        for key, ((digest, inputs, outputs, found), names) in records.items()
    }


def _share_parts(parts: _Raw) -> _Raw:
    """Return `parts` with each part, such as the `python` digest every rule holds, as one object, as _share_records does."""
    shared: dict[tuple[str, str], tuple[str, str]] = {}
    share = shared.setdefault
    return {key: tuple([share(part, part) for part in value]) for key, value in parts.items()}


def _append(connection: sqlite3.Connection, table: _Table, changes: list[tuple[Any, Any]]) -> None:
    """Log `changes` to `table`, each a key with its new value, or None to drop it."""
    if not changes:
        return
    data = pickle.dumps(tuple(changes), _PICKLE_PROTOCOL)
    connection.execute("INSERT INTO log (name, data) VALUES (?, ?)", (table, data))


def _append_hashes(connection: sqlite3.Connection, changes: HashChanges) -> None:
    _append(
        connection,
        _Table.HASHES,
        [
            *((path, None) for path in changes.removed),
            *((path, tuple(entry)) for path, entry in changes.saved.items()),
        ],
    )


def _save_sole(path: str, table: _Table, paths: frozenset[str]) -> None:
    if not os.path.exists(path):
        return
    with _open(path) as connection:
        _append(connection, table, [(_SOLE, paths)])


def _find_observed(path: str, targets: str) -> _Observed | None:
    """Return what save_observation saved for the watch of `targets`, or None where none is saved or the state can't be read."""
    observed = _try_read(path, lambda connection: _read_table(connection, _Table.OBSERVED))
    return None if observed is None else cast("_Observed | None", observed.get(targets))


def _try_read(path: str, read: Callable[[sqlite3.Connection], _T]) -> _T | None:
    """Return what `read` reads of the state in one transaction, or None where it is missing, unreadable, or of another schema."""
    if not os.path.exists(path):
        return None
    try:
        with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as connection:
            connection.execute("BEGIN")
            if connection.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION:
                return None
            return read(connection)
    except (sqlite3.DatabaseError, _UndecodableError):
        return None


@contextlib.contextmanager
def _open(path: str) -> Generator[sqlite3.Connection]:
    """Yield a connection inside a transaction that commits when the block succeeds, raising OSError when SQLite fails."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        try:
            connection = _connect(path)
        except sqlite3.DatabaseError:
            os.remove(path)
            connection = _connect(path)
        with contextlib.closing(connection):
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
    except sqlite3.Error as error:
        raise OSError(f"{path}: {error}") from error


def _connect(path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        connection.execute("PRAGMA synchronous = OFF")
        if connection.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION:
            tables = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
            drops = "".join(f'DROP TABLE "{name}"; ' for (name,) in tables.fetchall())
            connection.executescript(f"{drops}{_SCHEMA} PRAGMA user_version = {_SCHEMA_VERSION};")
        else:
            connection.executescript(_SCHEMA)
    except BaseException:
        connection.close()
        raise
    return connection

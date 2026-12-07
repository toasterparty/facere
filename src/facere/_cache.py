"""The hash cache, which pairs each file's hash with a stat taken before reading it, so an untouched file costs one stat, the directory listings, which do the same for each directory a walk of the tree enters, and the snapshot that a file a recipe first reports is compared against."""

import enum
import hashlib
import os
import posixpath
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import NamedTuple

from facere._context import (
    STATE_DIR_NAME,
    calc_path_key,
    holds_state,
    is_hidden_name,
    is_in_hidden_dir,
    is_outside_root,
    is_within,
    iter_self_and_parents,
)
from facere._filesystem import FileSystems
from facere._hash import feed

if sys.platform == "win32":
    from facere._filesystem import read_change_time_ns

# Timestamp granularity can't be known, from a timer tick to FAT's 2 s, so the margin is fixed.
_RACY_MARGIN_NS = 2_000_000_000
# Joins the names in a directory listing, since no name holds it.
_NAME_SEPARATOR = "/"

Stamp = str | tuple[object, ...]
"""What a stat shows of a file, or for a directory, of every entry in its tree, so a change shows as a different stamp even where the content ends as it was."""


class Entry(NamedTuple):
    """A file's hash with the stamp of the stat taken before reading it. `is_racy` holds where the file last changed within the margin before the start of the invocation that hashed it, so a change since could have left the stamp as it was."""

    stamp: str
    digest: str
    is_racy: bool


class Listing(NamedTuple):
    """A directory's entries, as calc_entries gives them, with the stamp of the stat taken before listing it. `is_racy` holds as an entry's does."""

    stamp: str
    entries: tuple[str, ...]
    is_racy: bool


class DirectoryListing(NamedTuple):
    """A directory's entries as a walk of the tree reads them, with the stamp of the stat taken before listing it: its subdirectories, less hidden ones and links, sorted, every entry that is neither a directory nor a link, joined by `/`, every link, and whether an entry is named like the state's directory, so the directory may hold another output directory's state.

    No name holds `/`, and joined names cost reading the state one string per directory rather than one per file, which only the walks that list every file pay.
    """

    stamp: str
    dirs: tuple[str, ...]
    files: str
    links: tuple[str, ...]
    has_state_dir: bool


class WalkedDirectory(NamedTuple):
    """A directory a walk reached, by its path relative to the root, as normalize returns it, and its absolute path, with its listing."""

    relative: str
    path: str
    listing: DirectoryListing

    def has_file(self, name: str) -> bool:
        """Say whether the directory holds an entry `name` that is not a directory, a link to a file included."""
        if name in self.listing.links:
            return not os.path.isdir(os.path.join(self.path, name))
        return f"{_NAME_SEPARATOR}{name}{_NAME_SEPARATOR}" in (
            f"{_NAME_SEPARATOR}{self.listing.files}{_NAME_SEPARATOR}"
        )

    def list_files(self) -> list[str]:
        """Return the names of the entries that are not directories, resolving each link now, since its target may change while the directory doesn't."""
        listing = self.listing
        files = listing.files.split(_NAME_SEPARATOR) if listing.files else []
        files.extend(
            name for name in listing.links if not os.path.isdir(os.path.join(self.path, name))
        )
        return files

    def list_names(self) -> list[str]:
        """Return the name of every entry but hidden directories."""
        listing = self.listing
        files = listing.files.split(_NAME_SEPARATOR) if listing.files else []
        return [*listing.dirs, *files, *listing.links]


class ListingChanges(NamedTuple):
    """The listings a DirectoryListings added or replaced, by directory, and the directories whose listings it dropped, since it last gave its changes."""

    saved: dict[str, DirectoryListing]
    removed: frozenset[str]


class Hashed(NamedTuple):
    stamp: Stamp
    digest: str


class HashChanges(NamedTuple):
    """The entries a cache added or replaced, and the paths whose entries it dropped, since it last gave its changes."""

    saved: dict[str, Entry]
    removed: frozenset[str]


class Look(enum.Enum):
    """What a fetch does where the session already saw the path.

    Only FIRST and AGAIN decide what the session saw, which is what the dependency engine was told. A CHECK compares against that, so however many recipes execute at once, none moves what another compares against.
    """

    FIRST = enum.auto()
    """Return what the session first saw, reading the path only if it saw nothing."""
    AGAIN = enum.auto()
    """Read the path now, and keep that as what the session saw."""
    CHECK = enum.auto()
    """Read the path now, leaving what the session saw."""


class HashCache:
    """The hashes of files and directory trees, from `entries` where a stat vouches for one, and what this session saw of each path.

    An entry is trusted where its stamp matches a stat of the file, it isn't racy, and its file system's timestamps prove something. The clock's reading as the cache is created, which starts the session, decides what is racy. Any thread may call any method: one lock guards the changes to save, and is never held while a file is read.
    """

    def __init__(self, entries: dict[str, Entry], file_systems: FileSystems | None = None) -> None:
        self._entries = entries
        self._start_ns = time.time_ns()
        self._file_systems = FileSystems() if file_systems is None else file_systems
        self._lock = threading.Lock()
        self._seen: dict[str, Hashed] = {}
        self._walked: set[str] = set()
        self._listed: dict[str, tuple[str, ...]] = {}
        self._saved: dict[str, Entry] = {}
        self._removed: set[str] = set()
        self._hashed = 0

    def fetch(
        self, path: str, look: Look = Look.FIRST, new_files: list[str] | None = None
    ) -> Hashed | None:
        """Return the stamp and hash of the file or directory tree at `path`, or None where nothing is there.

        A file a tree holds that had no entry, so is new since the tree was last hashed, is added to `new_files` where given.
        """
        if look is Look.FIRST:
            # One lookup, which a dict makes atomic with or without the GIL, so the common case takes no lock.
            seen = self._seen.get(path)
            if seen is not None:
                return seen
        try:
            info = os.stat(path)
            if stat.S_ISREG(info.st_mode):
                return self._fetch_file(path, info, look)
            if stat.S_ISDIR(info.st_mode):
                enclosing = frozenset({os.path.realpath(path)})
                hashed = self._fetch_tree(path, enclosing, look, new_files)
                with self._lock:
                    return self._keep(path, hashed, look)
            hashed = Hashed(_calc_stamp(path, info)[0], "O")
        except FileNotFoundError:
            if look is not Look.CHECK:
                with self._lock:
                    self._forget(path)
            return None
        with self._lock:
            return self._keep(path, hashed, look)

    def has_moved(self, path: str) -> bool:
        """Say whether the file at `path` differs from what the session saw of it, or was never seen."""
        with self._lock:
            seen = self._seen.get(path)
        return seen is None or self.fetch(path, Look.CHECK) != seen

    def fetch_mark(self, path: str) -> str | None:
        """Return what shows a change to the file at `path` without its old content: its stamp, or where its file system's timestamps prove nothing, its hash. None where nothing is there."""
        try:
            info = os.stat(path)
            if self._file_systems.is_trusted(path, info):
                return _calc_stamp(path, info)[0]
            return _hash_file(path, info.st_mode)
        except OSError:
            return None

    def get_seen_files(self) -> dict[str, str]:
        """Return the hash of each regular file the session saw, by path."""
        with self._lock:
            return {
                path: hashed.digest
                for path, hashed in self._seen.items()
                if hashed.digest[0] in "FX"
            }

    def get_counts(self) -> tuple[int, int]:
        """Return how many paths the session saw something at, each a stat or more, and how many files the cache read to hash."""
        with self._lock:
            return len(self._seen), self._hashed

    def get_listed(self) -> dict[str, tuple[str, ...]]:
        """Return calc_entries of each directory the session walked in a tree, as it last saw it, by path."""
        with self._lock:
            listed = dict(self._listed)
        return {path: calc_entries(names) for path, names in listed.items()}

    def take_changes(self, *, is_final: bool = False) -> HashChanges:
        """Return the changes since the last call, and forget them. Where `is_final`, also drop the entries of files gone from the trees walked."""
        if is_final:
            self._drop_unwalked()
        with self._lock:
            changes = HashChanges(self._saved, frozenset(self._removed))
            self._saved = {}
            self._removed = set()
        return changes

    def drop_unseen(self) -> None:
        """Drop the entry of each path the session saw nothing of. Call it once the session reached every rule, so the entries left are the files the project still reaches."""
        with self._lock:
            unseen = [path for path in self._entries if path not in self._seen]
            for path in unseen:
                self._forget(path)

    def _keep(self, path: str, hashed: Hashed, look: Look) -> Hashed:
        """Keep `hashed` as what the session saw of `path` as `look` asks, and return what the session now saw, or `hashed` for a CHECK. Each look is one dict operation, which a dict makes atomic with or without the GIL, so two threads looking FIRST at one unseen path agree."""
        if look is Look.FIRST:
            return self._seen.setdefault(path, hashed)
        if look is Look.AGAIN:
            self._seen[path] = hashed
        return hashed

    def _fetch_file(self, path: str, info: os.stat_result, look: Look) -> Hashed:
        """Return the stamp and hash of the file at `path`, which `info` describes, keeping it as what the session saw as `look` asks."""
        stamp, change_ns = _calc_stamp(path, info)
        # A trusted entry costs no lock: each step reads or writes one table entry, which a dict makes atomic with
        # or without the GIL.
        seen = self._seen.get(path)
        entry = self._entries.get(path)
        is_vouched = (
            entry is not None
            and entry.stamp == stamp
            and (seen is not None or not entry.is_racy)
            and self._file_systems.is_trusted(path, info)
        )
        if is_vouched:
            assert entry is not None
            return self._keep(path, Hashed(stamp, entry.digest), look)
        digest = _hash_file(path, info.st_mode)
        hashed = Hashed(stamp, digest)
        hashed_entry = Entry(stamp, digest, change_ns >= self._start_ns - _RACY_MARGIN_NS)
        with self._lock:
            self._hashed += 1
            if hashed_entry != self._entries.get(path):
                self._entries[path] = self._saved[path] = hashed_entry
                self._removed.discard(path)
            return self._keep(path, hashed, look)

    def _fetch_tree(
        self, path: str, enclosing: frozenset[str], look: Look, new_files: list[str] | None
    ) -> Hashed:
        """Return the stamp and hash of the tree at `path`, inside the resolved directories `enclosing`, which a link back into them must not enter again. The files it holds are each read now, whatever the session saw."""
        with self._lock:
            self._walked.add(path)
        digest = hashlib.sha256()
        stamps: list[tuple[str, Stamp]] = []
        with os.scandir(path) as scan:
            entries = sorted(scan, key=lambda entry: entry.name)
        if look is not Look.CHECK:
            names = tuple(entry.name for entry in entries)
            with self._lock:
                self._listed[path] = names
        for entry in entries:
            child = f"{path}/{entry.name}"
            try:
                hashed = self._fetch_entry(entry, child, enclosing, look, new_files)
            except FileNotFoundError:
                continue
            feed(digest, b"N", entry.name.encode("utf-8", "surrogateescape"))
            feed(digest, b"C", hashed.digest.encode("utf-8", "surrogateescape"))
            stamps.append((entry.name, hashed.stamp))
        return Hashed(tuple(stamps), "D" + digest.hexdigest())

    def _fetch_entry(
        self,
        entry: os.DirEntry[str],
        child: str,
        enclosing: frozenset[str],
        look: Look,
        new_files: list[str] | None,
    ) -> Hashed:
        """Return the stamp and hash of what the tree entry `entry`, at `child`, names: a link that dangles or loops back into the tree as its text."""
        if entry.is_dir():
            resolved = os.path.realpath(child)
            if resolved in enclosing:
                return _hash_link(child)
            return self._fetch_tree(child, enclosing | {resolved}, look, new_files)
        if entry.is_file():
            with self._lock:
                is_new = child not in self._entries
            # A tree reads each file it holds now, whatever the session saw.
            again = Look.CHECK if look is Look.CHECK else Look.AGAIN
            hashed = self._fetch_file(child, os.stat(child), again)
            if is_new and new_files is not None:
                new_files.append(child)
            return hashed
        if entry.is_symlink():
            return _hash_link(child)
        return Hashed(_calc_link_stamp(child), "O")

    def _forget(self, path: str) -> None:
        """Drop what the session saw of `path` and its entry. Call it with the lock held."""
        self._seen.pop(path, None)
        if self._entries.pop(path, None) is not None:
            self._saved.pop(path, None)
            self._removed.add(path)

    def _drop_unwalked(self) -> None:
        """Drop the entry of each file inside a tree this session walked that no walk kept or that is gone since, so the entries a tree holds are the files it held when last hashed."""
        with self._lock:
            if not self._walked:
                return
            candidates = [
                path
                for path in self._entries
                if any(parent in self._walked for parent in iter_self_and_parents(path))
            ]
            unseen = [path for path in candidates if path not in self._seen]
        gone = [path for path in candidates if not os.path.lexists(path)]
        with self._lock:
            for path in (*unseen, *gone):
                self._forget(path)


class Snapshot:
    """The files under the root outside the output directory and hidden directories, as they stood before a session's first rule executed. Any thread may ask it."""

    def __init__(self, cache: HashCache, out_dir: str, files: Iterable[str]) -> None:
        """Take the mark of each of `files`, which DirectoryListings.iter_files gives."""
        self._cache = cache
        self._out_dir = out_dir
        self._marks = {path: cache.fetch_mark(path) for path in files}
        self._lock = threading.Lock()
        self._paths_by_key: dict[str, list[str]] | None = None

    def has_moved(self, path: str) -> bool:
        """Say whether the file at `path`, as normalize returns it, changed since the snapshot or is new since, where the snapshot can tell. A file outside the root, or in a directory the listing never enters, counts as unchanged."""
        if path in self._marks:
            mark = self._cache.fetch_mark(path)
            return mark is None or mark != self._marks[path]
        if not self._is_listed(path):
            return False
        # On a file system that ignores case, a report may spell a file the listing holds differently.
        mark = self._cache.fetch_mark(path)
        return mark is None or mark not in self._find_marks_by_key(calc_path_key(path))

    def _is_listed(self, path: str) -> bool:
        if is_outside_root(path) or is_within(path, self._out_dir) or is_in_hidden_dir(path):
            return False
        directory = posixpath.dirname(path)
        return not any(
            os.path.islink(parent) or holds_state(parent)
            for parent in iter_self_and_parents(directory)
        )

    def _find_marks_by_key(self, key: str) -> list[str | None]:
        with self._lock:
            if self._paths_by_key is None:
                self._paths_by_key = {}
                for listed in self._marks:
                    self._paths_by_key.setdefault(calc_path_key(listed), []).append(listed)
            paths = self._paths_by_key.get(key, [])
        return [self._marks[listed] for listed in paths]


class DirectoryListings:
    """The listing of each directory under the root a walk enters, from `saved` where a stat vouches for it, so an unchanged directory costs one stat.

    A directory's stamp changes whenever an entry is added, removed, or renamed in it, though not when a file in it is written, which a walk never needs. A saved listing is trusted where its stamp matches a stat of the directory and its file system's timestamps prove something. A listing read while its directory last changed within the margin before the clock's reading as the listings are created, which starts the session, is racy: it serves the walk that read it, but is neither trusted nor saved, so each later walk reads the directory again, as the hash cache rehashes a racy file. Any thread may walk.
    """

    def __init__(
        self, root: str, saved: dict[str, DirectoryListing], file_systems: FileSystems
    ) -> None:
        self._root = root
        self._saved = saved
        self._start_ns = time.time_ns()
        self._file_systems = file_systems
        self._lock = threading.Lock()
        # What the session last read of each directory it read rather than trusted, racy ones included.
        self._read: dict[str, DirectoryListing] = {}
        self._changed: dict[str, DirectoryListing | None] = {}
        # Whether a directory was read or dropped since the last prune, so a saved listing may be reached no more.
        self._is_prune_due = False

    def walk(
        self, out_dir: str, is_skipped: Callable[[str], bool] | None = None
    ) -> Iterator[WalkedDirectory]:
        """Yield each directory under the root, in pre-order with each directory's subdirectories sorted by name. Leaves out `out_dir`, hidden directories, directories holding Facere's state, linked directories, and the directories `is_skipped` names by their paths as normalize returns them, which it asks before reading them."""
        pending = ["."]
        while pending:
            relative = pending.pop()
            path = self._root if relative == "." else os.path.join(self._root, relative)
            listing = self._fetch(relative, path)
            if listing is None:
                continue
            if relative != "." and listing.has_state_dir and holds_state(path):
                continue
            yield WalkedDirectory(relative, path, listing)
            prefix = "" if relative == "." else f"{relative}/"
            for name in reversed(listing.dirs):
                child = f"{prefix}{name}"
                if not is_within(child, out_dir) and (is_skipped is None or not is_skipped(child)):
                    pending.append(child)

    def iter_files(self, out_dir: str) -> Iterator[str]:
        """Yield every file in the directories walk yields, as normalize returns them."""
        for walked in self.walk(out_dir):
            files = walked.list_files()
            if walked.relative == ".":
                yield from files
            else:
                prefix = f"{walked.relative}/"
                for name in files:
                    yield f"{prefix}{name}"

    def take_changes(self) -> ListingChanges:
        """Return the changes since the last call, and forget them. Where a directory was read or dropped since, also drop the listing of each directory the saved listings no longer reach from the root, as one removed or replaced by a file."""
        with self._lock:
            if self._is_prune_due:
                self._drop_unreached()
                self._is_prune_due = False
            changed = self._changed
            self._changed = {}
        return ListingChanges(
            {path: listing for path, listing in changed.items() if listing is not None},
            frozenset(path for path, listing in changed.items() if listing is None),
        )

    def _fetch(self, relative: str, path: str) -> DirectoryListing | None:
        """Return the listing of the directory `relative`, at `path`, or None where no directory is there."""
        try:
            info = os.stat(path)
            if not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(path)
            stamp, change_ns = _calc_stamp(path, info)
            is_trusted = self._file_systems.is_trusted(path, info)
            saved = self._saved.get(relative)
            if is_trusted and saved is not None and saved.stamp == stamp:
                return saved
            listing = _read_listing(path, stamp)
        except OSError:
            with self._lock:
                self._read.pop(relative, None)
                self._drop(relative)
            return None
        with self._lock:
            self._is_prune_due = True
            self._read[relative] = listing
            if is_trusted and change_ns < self._start_ns - _RACY_MARGIN_NS:
                self._saved[relative] = self._changed[relative] = listing
            else:
                self._drop(relative)
        return listing

    def _drop(self, relative: str) -> None:
        """Drop the saved listing of the directory `relative`. Call it with the lock held."""
        if self._saved.pop(relative, None) is not None:
            self._is_prune_due = True
            self._changed[relative] = None

    def _drop_unreached(self) -> None:
        """Drop each saved listing that no chain of listings from the root names, each as the session last read it, else as saved. Call it with the lock held."""
        reached = set()
        pending = ["."]
        while pending:
            relative = pending.pop()
            listing = self._read.get(relative) or self._saved.get(relative)
            if listing is None:
                continue
            reached.add(relative)
            prefix = "" if relative == "." else f"{relative}/"
            pending.extend(f"{prefix}{name}" for name in listing.dirs)
        for relative in [relative for relative in self._saved if relative not in reached]:
            del self._saved[relative]
            self._changed[relative] = None


def _read_listing(path: str, stamp: str) -> DirectoryListing:
    dirs = []
    files = []
    links = []
    has_state_dir = False
    with os.scandir(path) as scan:
        for entry in scan:
            # A type that can't be read counts as a file's, as os.walk counts it.
            try:
                is_link = entry.is_symlink()
                is_dir = not is_link and entry.is_dir()
            except OSError:
                is_link = is_dir = False
            if is_link:
                links.append(entry.name)
            elif not is_dir:
                files.append(entry.name)
            elif not is_hidden_name(entry.name):
                dirs.append(entry.name)
            has_state_dir = has_state_dir or entry.name == STATE_DIR_NAME
    return DirectoryListing(
        stamp, tuple(sorted(dirs)), _NAME_SEPARATOR.join(files), tuple(links), has_state_dir
    )


def calc_entries(names: Iterable[str]) -> tuple[str, ...]:
    """Return the entry names a directory listing gave, less hidden ones, sorted, so they compare equal whatever order the listing gave them in."""
    return tuple(sorted(name for name in names if not is_hidden_name(name)))


def fetch_file_stamp(path: str) -> str | None:
    """Return the stamp of the regular file at `path`, as an entry holds it, or None where none is there."""
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):
            return None
        return _calc_stamp(path, info)[0]
    except OSError:
        return None


def poll_file(
    path: str, last: Entry | None, start_ns: int, file_systems: FileSystems
) -> Entry | None:
    """Return the hash of the file at `path` with its stamp, as a poll outside any session finds it: `last` where a stat vouches for it, as a session trusts an entry, or else a hash read now. `start_ns` is when the poll started, which decides what is racy. None where no regular file is there."""
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):
            return None
        stamp, change_ns = _calc_stamp(path, info)
        if _is_vouched(last, stamp, path, info, file_systems):
            return last
        digest = _hash_file(path, info.st_mode)
    except OSError:
        return None
    return Entry(stamp, digest, change_ns >= start_ns - _RACY_MARGIN_NS)


def poll_directory(
    path: str, last: Listing | None, start_ns: int, file_systems: FileSystems
) -> Listing | None:
    """Return the entries of the directory at `path` with its stamp, as poll_file does for a file: `last` where a stat vouches for it, or else a listing read now. None where no directory is there."""
    try:
        info = os.stat(path)
        if not stat.S_ISDIR(info.st_mode):
            return None
        stamp, change_ns = _calc_stamp(path, info)
        if _is_vouched(last, stamp, path, info, file_systems):
            return last
        entries = calc_entries(os.listdir(path))
    except OSError:
        return None
    return Listing(stamp, entries, change_ns >= start_ns - _RACY_MARGIN_NS)


def _is_vouched(
    last: Entry | Listing | None,
    stamp: str,
    path: str,
    info: os.stat_result,
    file_systems: FileSystems,
) -> bool:
    return (
        last is not None
        and last.stamp == stamp
        and not last.is_racy
        and file_systems.is_trusted(path, info)
    )


def _calc_stamp(path: str, info: os.stat_result) -> tuple[str, int]:
    """Return the stamp of the file at `path` that `info` describes, and when it last changed, its content or metadata."""
    change_ns = read_change_time_ns(path) if sys.platform == "win32" else info.st_ctime_ns
    return _format_stamp(info, change_ns), max(info.st_mtime_ns, change_ns)


def _hash_link(path: str) -> Hashed:
    return Hashed(_calc_link_stamp(path), "L" + os.readlink(path))


def _calc_link_stamp(path: str) -> str:
    """Return the stamp of the link at `path` itself, which on Windows leaves out the change time, since reading it would follow the link."""
    info = os.lstat(path)
    return _format_stamp(info, info.st_ctime_ns)


def _format_stamp(info: os.stat_result, change_ns: int) -> str:
    return f"{info.st_size}:{info.st_mtime_ns}:{change_ns}:{info.st_ino}:{info.st_mode}"


def _hash_file(path: str, mode: int) -> str:
    """Return a digest of the file's bytes and, outside Windows, its executable bit."""
    with open(path, "rb") as file:
        content = hashlib.file_digest(file, "sha256").hexdigest()
    is_executable = sys.platform != "win32" and bool(mode & stat.S_IXUSR)
    return ("X" if is_executable else "F") + content

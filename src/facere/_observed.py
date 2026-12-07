"""What a cycle of a watch observed, saved in the state so the watch knows what to poll: each file it read with the hash of what it found, each directory it listed with its entries, or a digest of them past MAX_RECORDED_ENTRIES, and which of those lie in a declared output, so the watch tells Facere's own writes from an edit.

Only a cycle records it, since an invocation that built nothing leaves no output directory, while a cycle must leave what to wait on. A hidden path is never kept, so it never starts a cycle.
"""

import hashlib
import os
from collections.abc import Collection, Container, Iterable

from facere import _state
from facere._cache import HashCache, calc_entries, fetch_file_stamp
from facere._context import Context, find_project_path, is_hidden
from facere._state import ABSENT

# The hash of a file collection read that changed before it was hashed. It matches no content, so the watch starts a
# cycle at once.
_MOVED = "?"

MAX_RECORDED_ENTRIES = 256
"""The most entries the record keeps of a directory by name. It keeps one with more as a digest of them."""


class Observed:
    """What one invocation observed, through all its batches, for the watch of `targets`.

    `files` holds each file's hash, `dirs` each directory's entries, as calc_entries gives them, and `outputs` the paths among them that lie in a declared output. `reads` holds each file collection opened that awaits its hash, with the stamp it had as it was opened, or None where nothing was there.
    """

    __slots__ = ("_is_extending", "dirs", "files", "outputs", "reads", "saved_digest", "targets")

    def __init__(self, targets: list[str]) -> None:
        self.targets = calc_watch_key(targets)
        self.files: dict[str, str] = {}
        self.dirs: dict[str, tuple[str, ...]] = {}
        self.outputs: set[str] = set()
        self.reads: dict[str, str | None] = {}
        self.saved_digest: str | None = None
        self._is_extending = False

    def add_session(
        self,
        cache: HashCache,
        absent: Collection[str],
        declared_outputs: Iterable[str],
        failed_outputs: Iterable[str],
    ) -> None:
        """Add what a batch's session saw through `cache`, with the inputs it found `absent`, noting which paths lie in one of `declared_outputs`, then hash the files collection opened. What an earlier batch saw of a path is replaced, and the `failed_outputs` of rules that failed are left out, since what a failed recipe left is stale whatever its content."""
        files = cache.get_seen_files()
        dirs = cache.get_listed()
        paths = {*files, *dirs, *absent}
        outputs = _find_within(paths, declared_outputs, dirs)
        self._add(files, dirs, absent, outputs, _find_within(outputs, failed_outputs, dirs))
        self._resolve_reads(cache)

    def note_collection_failed(self) -> None:
        """Extend the saved observation from now on rather than replace it, so the watch still waits on what the last collected cycle observed."""
        self._is_extending = True

    def _add(
        self,
        files: dict[str, str],
        dirs: dict[str, tuple[str, ...]],
        absent: Iterable[str],
        outputs: set[str],
        excluded: Iterable[str],
    ) -> None:
        """Add what a batch observed, leaving out `excluded`. Call it before _resolve_reads, whose hashes it must not replace."""
        # A file collection read that changed since stays changed until a collection reads it again.
        for path in absent:
            if path not in files and self.files.get(path) != _MOVED:
                self.files[path] = ABSENT
        for path, digest in files.items():
            if self.files.get(path) != _MOVED:
                self.files[path] = digest
        self.dirs.update(dirs)
        self.outputs |= outputs
        for path in excluded:
            self.files.pop(path, None)
            self.dirs.pop(path, None)
            self.outputs.discard(path)

    def add_absent(self, path: str) -> None:
        """Keep `path` as a file that was not there, unless something was seen of it."""
        self.files.setdefault(path, ABSENT)

    def _resolve_reads(self, cache: HashCache) -> None:
        """Give each file collection opened the hash `cache` finds, or where it changed since it was opened, one that matches no content."""
        for path, stamp in self.reads.items():
            hashed = cache.fetch(path)
            if hashed is None:
                self.files[path] = ABSENT if stamp is None else _MOVED
            else:
                self.files[path] = hashed.digest if hashed.stamp == stamp else _MOVED
        self.reads.clear()

    def save(self, state_path: str) -> None:
        """Save what was observed as the watch's observation, unless it is what was saved already, hashing afresh the files collection opened that no build hashed. Raises OSError where the state can't be written."""
        if self.reads:
            self._resolve_reads(HashCache({}))
        observation = _state.Observation(
            {path: digest for path, digest in self.files.items() if not is_hidden(path)},
            {path: _cap(entries) for path, entries in self.dirs.items() if not is_hidden(path)},
            frozenset(path for path in self.outputs if not is_hidden(path)),
        )
        saved = None
        if self._is_extending or self.saved_digest is None:
            saved = _state.load_observation(state_path, self.targets)
        if self._is_extending and saved is not None:
            observation = _merge(saved[1], observation)
        digest = _calc_digest(observation)
        if digest != self.saved_digest and (saved is None or saved[0] != digest):
            _state.save_observation(state_path, self.targets, digest, observation)
        self.saved_digest = digest


def calc_watch_key(targets: list[str]) -> str:
    """Return what a watch of `targets` saves its observation under, so watches of other targets on one output directory keep their own."""
    return "\0".join(targets)


def note_read(observed: Observed, context: Context, path: str) -> None:
    """Keep the stamp of the file at the absolute `path`, which collection is about to open, where it is the project's own: under the root, outside the output directory, and in no hidden directory."""
    relative = _find_project_path(context, path)
    if relative is None or relative in observed.reads or os.path.isdir(path):
        return
    observed.reads[relative] = fetch_file_stamp(path)


def note_listed(observed: Observed, context: Context, path: str) -> None:
    """Keep calc_entries of the directory at the absolute `path`, which collection is about to list, where it is the project's own. Listed first, so an entry added before collection lists it starts a cycle rather than going unseen."""
    relative = _find_project_path(context, path)
    if relative is None or relative in observed.dirs:
        return
    try:
        names = os.listdir(path)
    except OSError:
        return
    observed.dirs[relative] = calc_entries(names)


def note_walked(observed: Observed, relative: str, names: Iterable[str]) -> None:
    """Keep calc_entries of `names`, the entries of the directory `relative`, the project's own, as the walk for fac.py files listed it, unless an earlier listing was kept. What the walk used, rather than a listing now, so an entry added since starts a cycle."""
    if relative not in observed.dirs:
        observed.dirs[relative] = calc_entries(names)


def _find_project_path(context: Context, path: str) -> str | None:
    """Return the absolute `path` as normalize returns it, the root itself included, where it is the project's own."""
    if path == context.root:
        return "."
    relative = find_project_path(context.root, context.out_dir, path)
    return None if relative is None or is_hidden(relative) else relative


def _find_within(paths: set[str], outputs: Iterable[str], dirs: Container[str]) -> set[str]:
    """Return those of `paths` that are one of `outputs` or lie in one of them that is among `dirs`, the directories a session walked."""
    exact = paths.intersection(outputs)
    prefixes = tuple(f"{path}/" for path in exact if path in dirs)
    if not prefixes:
        return exact
    return exact | {path for path in paths if path.startswith(prefixes)}


def _cap(entries: tuple[str, ...]) -> tuple[str, ...] | str:
    if len(entries) > MAX_RECORDED_ENTRIES:
        return _state.calc_entries_digest(entries)
    return entries


def _merge(saved: _state.Observation, observation: _state.Observation) -> _state.Observation:
    return _state.Observation(
        {**saved.files, **observation.files},
        {**saved.dirs, **observation.dirs},
        saved.outputs | observation.outputs,
    )


def _calc_digest(observation: _state.Observation) -> str:
    text = repr(
        (
            sorted(observation.files.items()),
            sorted(observation.dirs.items()),
            sorted(observation.outputs),
        )
    )
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()

"""Watch mode: a supervisor that runs no collection and holds no lock. Each cycle it starts a fresh `fac` on the same arguments, which records in the state what it observed, then polls that until a change in content or directory entries, and starts the next cycle, stopping one still running first.

A process per cycle, rather than an invocation in this one, since Python cannot kill a thread, so a recipe serving from Python itself could never be restarted.
"""

import os
import posixpath
import subprocess
import sys
import time
from collections.abc import Iterable

from facere import _state
from facere._cache import Entry, Listing, poll_directory, poll_file
from facere._context import FAC_PY_NAME
from facere._diagnostics import format_path, override
from facere._filesystem import FileSystems
from facere._frozen import Frozen
from facere._signals import Signals, send_interrupt, send_stop, watch_signals
from facere._summary import Outcome, Summary, format_summary

WATCHING = "fac: watching for changes"
"""The line that ends each cycle, for an editor to match."""
_POLL_S = 0.5
# How long no further change must arrive before a cycle starts, so Save All and a formatter's rewrite start one.
_QUIET_S = 0.1
# How long an interrupted cycle gets to end on its own, as one the terminal's Ctrl-C reached does, before it is
# interrupted itself.
_INTERRUPT_WAIT_S = 2.0


class _Digested(Frozen):
    """A directory the record keeps as calc_entries_digest of its entries, compared by that digest alone. `entries` are those a listing with that digest gave, or None where this process saw none."""

    __slots__ = ("digest", "entries")
    digest: str
    entries: tuple[str, ...] | None

    def __init__(self, digest: str, entries: tuple[str, ...] | None) -> None:
        object.__setattr__(self, "digest", digest)
        object.__setattr__(self, "entries", entries)

    @override
    def __eq__(self, other: object) -> bool:
        if type(other) is not _Digested:
            return NotImplemented
        return self.digest == other.digest

    @override
    def __hash__(self) -> int:
        return hash(self.digest)


_Seen = str | tuple[str, ...] | _Digested
# What a look found of a path: a file's hash, or ABSENT where none was there, or a directory's entries, none where
# none was there, since a directory gone lists as an empty one does, digested where the record keeps them so.
_Change = tuple[_Seen, _Seen]
# What a path held before a change, and after it, never the same.


def watch(cycle_args: list[str], root: str, state_path: str, targets: str) -> int:
    """Run a cycle of `fac CYCLE_ARGS...` whenever what the last one observed changes, until interrupted or stopped, and return the exit status, after printing the closing line. `cycle_args` make each cycle record what it observed in `state_path`, under `targets`."""
    start_s = time.perf_counter()
    with watch_signals() as signals:
        outcome = _Supervisor(cycle_args, root, state_path, targets, signals).run()
    print(format_summary(Summary(), time.perf_counter() - start_s, outcome), file=sys.stderr)
    signals.end_if_hung_up()
    return outcome.value


class _Supervisor:
    """The watch: what the last cycle observed, `files` mapping each path to the hash the cycle found and `dirs` each to its entries, and this process's latest look at each, which a stat vouches for as the hash cache's entries are vouched for."""

    def __init__(
        self, cycle_args: list[str], root: str, state_path: str, targets: str, signals: Signals
    ) -> None:
        self._cycle_args = cycle_args
        self._root = root
        self._start_dir = os.getcwd()
        self._state_path = state_path
        self._targets = targets
        self._signals = signals
        self._file_systems = FileSystems()
        self._files: dict[str, str] = {}
        self._dirs: dict[str, tuple[str, ...] | str] = {}
        self._outputs: frozenset[str] = frozenset()
        self._file_looks: dict[str, Entry | None] = {}
        self._dir_looks: dict[str, Listing | None] = {}
        # Each directory the last cycle recorded as a digest, with the entries of the listing that first matched it, so
        # the line starting a cycle can name the files added to it or removed from it.
        self._matched: dict[str, _Digested] = {}
        # The digest of the observation loaded last, which changes whenever a cycle saves another.
        self._loaded_digest: str | None = None
        # Each path, keyed as _calc_looked keys it, whose change started a cycle that did not finish, with what it held
        # then.
        self._handed: dict[str, _Seen] = {}
        self._cycle: subprocess.Popen[bytes] | None = None

    def run(self) -> Outcome:
        try:
            return self._watch()
        except KeyboardInterrupt:
            self._end_cycle()
            return Outcome.INTERRUPTED
        except OSError as error:
            print(f"fac: error: watch mode could not start a cycle: {error}", file=sys.stderr)
            return Outcome.UNSTARTED

    def _watch(self) -> Outcome:
        changes: dict[str, _Change] = {}
        while True:
            if changes:
                print(self._format_change(changes), file=sys.stderr, flush=True)
            handed = {path: after for path, (_, after) in changes.items()}
            moved, status = self._run_cycle()
            if self._signals.is_stop_requested:
                return Outcome.STOPPED
            # A cycle that did not finish, as one that failed collection, may have left what started it unread, so
            # until a cycle finishes, those changes count no more.
            if status == Outcome.FINISHED.value:
                self._handed.clear()
            else:
                self._handed.update(handed)
            # Loaded first, so a change made once the line is out is told from what the cycle recorded by name.
            self._load()
            print(WATCHING, file=sys.stderr, flush=True)
            found = self._wait_for_change(moved)
            if found is None:
                return Outcome.STOPPED
            changes = found

    def _run_cycle(self) -> tuple[dict[str, _Change], int]:
        """Run one cycle, asking it to stop gracefully once something it may already have read changes, and return what changed during it with the cycle's exit status.

        Each path is compared against what the cycle recorded of it, once it saves what it observed, as it does before a task, which may never end, and until then against what this process saw as the cycle started.
        """
        cycle = self._cycle = self._start_cycle()
        before = self._calc_looked(is_cycling=True)
        moved: dict[str, _Change] = {}
        is_stop_sent = False
        while True:
            try:
                status = cycle.wait(_POLL_S)
                break
            except subprocess.TimeoutExpired:
                pass
            if not moved:
                if (
                    _state.fetch_observation_digest(self._state_path, self._targets)
                    != self._loaded_digest
                ):
                    self._load()
                    before.update(self._calc_observed(is_cycling=True))
                self._sweep(is_cycling=True)
                looked = self._calc_looked(is_cycling=True)
                moved = {
                    path: (before[path], seen)
                    for path, seen in looked.items()
                    if before.get(path, seen) != seen
                }
            if (moved or self._signals.is_stop_requested) and not is_stop_sent:
                send_stop(cycle)
                is_stop_sent = True
        self._cycle = None
        return moved, status

    def _start_cycle(self) -> subprocess.Popen[bytes]:
        command = [sys.executable, "-m", "facere", *self._cycle_args]
        if sys.platform == "win32":
            # So CTRL_BREAK_EVENT reaches the cycle alone. The cycle turns Ctrl-C, which this disables, back on.
            return subprocess.Popen(command, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        return subprocess.Popen(command)

    def _end_cycle(self) -> None:
        """Wait for an interrupted cycle to end, interrupting it where the interrupt did not reach it, and killing it at a second interrupt."""
        cycle = self._cycle
        if cycle is None:
            return
        try:
            try:
                cycle.wait(_INTERRUPT_WAIT_S)
            except subprocess.TimeoutExpired:
                send_interrupt(cycle)
                cycle.wait()
        except KeyboardInterrupt:
            cycle.kill()
            cycle.wait()

    def _load(self) -> None:
        """Take what the last cycle observed as what to compare against, starting each new path's look from the hash cache's entry."""
        loaded = _state.load_observation(self._state_path, self._targets)
        if loaded is None:
            self._loaded_digest = None
            observation = _state.Observation({}, {}, frozenset())
            entries = {}
        else:
            self._loaded_digest, observation = loaded
            entries = _state.load_hashes(self._state_path)
        files = dict(observation.files)
        # A cycle that failed before collection observed nothing, so writing the root's fac.py starts the next.
        if FAC_PY_NAME not in files:
            files[FAC_PY_NAME] = _get_digest(self._look_file(FAC_PY_NAME, None, time.time_ns()))
        self._files = files
        self._dirs = dict(observation.dirs)
        self._outputs = observation.outputs
        self._file_looks = {
            path: self._file_looks.get(path) or entries.get(path) for path in self._files
        }
        self._dir_looks = {path: self._dir_looks.get(path) for path in self._dirs}
        self._match_digested()

    def _match_digested(self) -> None:
        """Keep, for each directory recorded as a digest, the entries of a listing with that digest, looking at it now where none is kept yet."""
        start_ns = time.time_ns()
        matched = {}
        for path, recorded in self._dirs.items():
            if not isinstance(recorded, str):
                continue
            kept = self._matched.get(path)
            if kept is None or kept.digest != recorded:
                self._dir_looks[path] = self._look_dir(path, self._dir_looks[path], start_ns)
                kept = _calc_digested(self._dir_looks[path])
            if kept.digest == recorded:
                matched[path] = kept
        self._matched = matched

    def _wait_for_change(self, moved: dict[str, _Change]) -> dict[str, _Change] | None:
        """Wait until what differs from what the last cycle observed has stopped changing, and return each change with those in `moved`, what changed during that cycle, or None once a stop is asked for. A cycle a change stopped is followed at once."""
        while True:
            if not moved:
                self._sweep(is_cycling=False)
                while not self._find_changes():
                    if self._sleep(_POLL_S):
                        return None
                    self._sweep(is_cycling=False)
            while True:
                looked = self._calc_looked(is_cycling=False)
                if self._sleep(_QUIET_S):
                    return None
                self._sweep(is_cycling=False)
                if self._calc_looked(is_cycling=False) == looked:
                    break
            changes = self._find_changes()
            for path, (before, after) in moved.items():
                now = looked.get(path, after)
                changes.setdefault(path, (before, after if now == before else now))
            if changes:
                return changes

    def _sleep(self, seconds: float) -> bool:
        """Sleep for `seconds`, and return whether a stop was asked for."""
        time.sleep(seconds)
        return self._signals.is_stop_requested

    def _sweep(self, *, is_cycling: bool) -> None:
        """Look at each path again, which while `is_cycling` leaves out the outputs, which the cycle writes."""
        start_ns = time.time_ns()
        skipped = self._get_skipped(is_cycling=is_cycling)
        for path in self._files:
            if path not in skipped:
                self._file_looks[path] = self._look_file(path, self._file_looks[path], start_ns)
        for path in self._dirs:
            if path not in skipped:
                self._dir_looks[path] = self._look_dir(path, self._dir_looks[path], start_ns)

    def _look_file(self, path: str, last: Entry | None, start_ns: int) -> Entry | None:
        absolute = os.path.join(self._root, path)
        return poll_file(absolute, last, start_ns, self._file_systems)

    def _look_dir(self, path: str, last: Listing | None, start_ns: int) -> Listing | None:
        absolute = os.path.join(self._root, path)
        return poll_directory(absolute, last, start_ns, self._file_systems)

    def _calc_looked(self, *, is_cycling: bool) -> dict[str, _Seen]:
        """Return what each path held as last looked at, which while `is_cycling` leaves out the outputs. A directory's path ends in `/`."""
        return self._build_keyed(
            ((path, _get_digest(look)) for path, look in self._file_looks.items()),
            ((path, self._calc_looked_dir(path, look)) for path, look in self._dir_looks.items()),
            is_cycling=is_cycling,
        )

    def _calc_looked_dir(self, path: str, look: Listing | None) -> _Seen:
        if isinstance(self._dirs[path], str):
            return _calc_digested(look)
        return _get_listed_entries(look)

    def _calc_observed(self, *, is_cycling: bool) -> dict[str, _Seen]:
        """Return what the last cycle observed of each path, keyed as _calc_looked keys them."""
        return self._build_keyed(
            self._files.items(),
            (
                (path, self._get_observed_dir(path, recorded))
                for path, recorded in self._dirs.items()
            ),
            is_cycling=is_cycling,
        )

    def _get_observed_dir(self, path: str, recorded: tuple[str, ...] | str) -> _Seen:
        if not isinstance(recorded, str):
            return recorded
        return self._matched.get(path) or _Digested(recorded, None)

    def _build_keyed(
        self,
        files: Iterable[tuple[str, str]],
        dirs: Iterable[tuple[str, _Seen]],
        *,
        is_cycling: bool,
    ) -> dict[str, _Seen]:
        skipped = self._get_skipped(is_cycling=is_cycling)
        keyed: dict[str, _Seen] = {path: seen for path, seen in files if path not in skipped}
        keyed.update((f"{path}/", seen) for path, seen in dirs if path not in skipped)
        return keyed

    def _get_skipped(self, *, is_cycling: bool) -> frozenset[str]:
        """Return the paths a look leaves out: while `is_cycling`, the outputs, which the cycle writes."""
        return self._outputs if is_cycling else frozenset()

    def _find_changes(self) -> dict[str, _Change]:
        """Return the change in each path whose content or entries, as last looked at, differ from what the last cycle observed and from what started a cycle that did not finish, keyed as _calc_looked keys them."""
        looked = self._calc_looked(is_cycling=False)
        return {
            path: (seen, looked[path])
            for path, seen in self._calc_observed(is_cycling=False).items()
            if looked[path] not in (seen, self._handed.get(path))
        }

    def _format_change(self, changes: dict[str, _Change]) -> str:
        """Return the line starting a cycle, which names the one file `changes` modified, added, or removed, relative to the working directory, or counts the files. A directory's change counts as the files added to it or removed from it, or where the entries it held before are unknown, as one file, the directory itself."""
        files: set[str] = set()
        for path, (before, after) in changes.items():
            if not path.endswith("/"):
                files.add(path)
                continue
            directory = path.removesuffix("/")
            before_entries = _find_entries(before)
            after_entries = _find_entries(after)
            if before_entries is None or after_entries is None:
                files.add(directory)
                continue
            files.update(
                posixpath.normpath(posixpath.join(directory, name))
                for name in set(before_entries) ^ set(after_entries)
            )
        if len(files) != 1:
            return f"fac: {len(files)} files modified"
        (file,) = files
        return f"fac: {format_path(os.path.join(self._root, file), self._start_dir)} modified"


def _get_digest(look: Entry | None) -> str:
    return _state.ABSENT if look is None else look.digest


def _get_listed_entries(look: Listing | None) -> tuple[str, ...]:
    return () if look is None else look.entries


def _calc_digested(look: Listing | None) -> _Digested:
    entries = _get_listed_entries(look)
    return _Digested(_state.calc_entries_digest(entries), entries)


def _find_entries(seen: _Seen) -> tuple[str, ...] | None:
    """Return the entries of a directory as seen, or None where only their digest is known."""
    if isinstance(seen, _Digested):
        return seen.entries
    assert isinstance(seen, tuple)
    return seen

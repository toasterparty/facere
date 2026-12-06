"""`fac --watch` builds its targets, then builds them again on each change to what the last build read, restarting the tasks among them."""

import queue
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from facere import _state
from facere._observed import MAX_RECORDED_ENTRIES, calc_watch_key

from ..helpers import edit, is_running, mask_elapsed, run_in_new_console, state_dir, wait_for

WATCHING = "fac: watching for changes"
_DEADLINE_S = 30

# Started in a console of its own, as test/cli/test_stop.py's Ctrl-C driver is, it sends Ctrl-C once the watch's cycle runs
# its task's command, and reports the watch's exit and the PIDs of the cycle and the command.
_CTRL_C_DRIVER = """
import ctypes, json, subprocess, sys, time
from pathlib import Path

root, report = Path(sys.argv[1]), Path(sys.argv[2])
kernel32 = ctypes.windll.kernel32
assert kernel32.SetConsoleCtrlHandler(None, False)
watch = subprocess.Popen(
    [sys.executable, "-m", "facere", "--watch", "serve"], cwd=root, stderr=subprocess.PIPE, text=True
)
pid_files = [root / "build" / ".fac" / "lock.pid", root / "build" / "pid"]
deadline = time.monotonic() + 30
while not all(path.exists() and path.read_text() for path in pid_files):
    assert time.monotonic() < deadline, "the cycle never ran its command"
    time.sleep(0.01)
cycle_pid, command_pid = (int(path.read_text()) for path in pid_files)
assert kernel32.SetConsoleCtrlHandler(None, True)
assert kernel32.GenerateConsoleCtrlEvent(0, 0)
_, stderr = watch.communicate(timeout=30)
outcome = {"status": watch.returncode, "stderr": stderr, "pids": [cycle_pid, command_pid]}
report.write_text(json.dumps(outcome))
"""


class _Watch:
    """`fac --watch ARGS...` running in `root`, whose stderr lines a thread collects."""

    def __init__(self, root: Path, *args: str) -> None:
        command = [sys.executable, "-m", "facere", "--watch", *args]
        if sys.platform == "win32":
            # So CTRL_BREAK_EVENT reaches the watch alone, and never the test runner.
            self.process = subprocess.Popen(
                command,
                cwd=root,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        else:
            self.process = subprocess.Popen(command, cwd=root, stderr=subprocess.PIPE, text=True)
        self._lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def read_line(self) -> str:
        """Return the next line, with its elapsed time masked, waiting for it as long as the deadline allows."""
        try:
            return mask_elapsed(self._lines.get(timeout=_DEADLINE_S))
        except queue.Empty:
            raise AssertionError("fac --watch printed no line before the deadline") from None

    def read_cycle(self) -> list[str]:
        """Return the lines up to the next that ends a cycle, which it includes."""
        lines = [self.read_line()]
        while lines[-1] != WATCHING:
            lines.append(self.read_line())
        return lines

    def stop(self) -> int:
        """Stop the watch gracefully, and return its exit status."""
        if self.process.poll() is None:
            self.process.send_signal(
                signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM
            )
        try:
            return self.process.wait(_DEADLINE_S)
        except subprocess.TimeoutExpired:
            self.process.kill()
            raise

    def _read(self) -> None:
        assert self.process.stderr is not None
        for line in self.process.stderr:
            self._lines.put(line.rstrip("\n"))


@pytest.fixture
def watch(root: Path) -> Iterator[Callable[..., _Watch]]:
    """Return a function starting `fac --watch ARGS...` in the root, each stopped as the test ends."""
    started: list[_Watch] = []

    def start(*args: str) -> _Watch:
        started.append(_Watch(root, *args))
        return started[-1]

    yield start
    for session in started:
        session.stop()


def _wait_for_text(path: Path, text: str) -> None:
    deadline = time.monotonic() + _DEADLINE_S
    while not (path.exists() and path.read_text() == text):
        assert time.monotonic() < deadline, f"{path} never held {text!r}"
        time.sleep(0.01)


@pytest.mark.project("copy")
def test_a_save_rebuilds(root: Path, watch: Callable[..., _Watch]) -> None:
    session = watch("copy")
    assert session.read_cycle() == ["Finished in <elapsed>. Executed 1 rule.", WATCHING]

    (root / "source.txt").write_text("two\n")

    assert session.read_cycle() == [
        "fac: source.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "copy.txt").read_text() == "two\nother\n"


@pytest.mark.project("pages")
def test_a_save_to_a_file_a_glob_matched_rebuilds(root: Path, watch: Callable[..., _Watch]) -> None:
    session = watch("index")
    session.read_cycle()

    (root / "pages" / "a.txt").write_text("edited\n")

    assert session.read_cycle() == [
        "fac: pages/a.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "index.txt").read_text() == "edited\n"


@pytest.mark.project("pages")
def test_a_new_file_in_a_directory_a_glob_listed_rebuilds(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("index")
    session.read_cycle()

    (root / "pages" / "b.txt").write_text("b\n")

    assert session.read_cycle() == [
        "fac: pages/b.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "index.txt").read_text() == "a\nb\n"


@pytest.mark.project("glob_at_root")
def test_a_new_file_a_glob_at_the_root_lists_rebuilds(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("index")
    session.read_cycle()

    (root / "b.txt").write_text("b\n")

    assert session.read_cycle() == [
        "fac: b.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "index.txt").read_text() == "a\nb\n"


@pytest.mark.project("copy")
def test_a_new_top_level_directory_holding_a_fac_py_starts_a_cycle_that_loads_it(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("copy")
    session.read_cycle()

    (root / "lib").mkdir()
    (root / "lib" / "fac.py").write_text("def broken(:\n")

    lines = session.read_cycle()
    assert lines[0] == "fac: lib modified"
    assert lines[1].startswith("lib/fac.py:1:")


@pytest.mark.project("pages")
def test_a_new_file_in_a_directory_of_more_entries_than_the_record_keeps_is_named(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    for index in range(MAX_RECORDED_ENTRIES):
        (root / "pages" / f"{index}.txt").write_text("")
    session = watch("index")
    session.read_cycle()

    (root / "pages" / "new.txt").write_text("new\n")

    assert session.read_cycle() == [
        "fac: pages/new.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]


@pytest.mark.project("copy")
def test_a_directory_recorded_as_a_digest_the_watch_never_saw_listed_as_recorded_is_named_itself(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    # As though a cycle had recorded the directory's digest and the directory changed before the watch listed it. A
    # cycle that fails collection extends that record rather than replacing it.
    state = str(state_dir(root / "build") / "state.db")
    observation = _state.Observation({}, {"big": "/digest"}, frozenset())
    _state.save_observation(state, calc_watch_key(["copy"]), "seeded", observation)
    (root / "big").mkdir()
    edit(root / "fac.py", "def copy(", "def copy(:")
    session = watch("copy")
    session.read_cycle()

    assert session.read_cycle()[0] == "fac: big modified"


@pytest.mark.project("pages")
def test_a_file_removed_from_a_directory_a_glob_listed_is_named_once(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("index")
    session.read_cycle()

    (root / "pages" / "a.txt").unlink()

    assert session.read_cycle()[0] == "fac: pages/a.txt modified"


@pytest.mark.project("copy")
def test_a_change_to_several_files_counts_them(root: Path, watch: Callable[..., _Watch]) -> None:
    session = watch("copy")
    session.read_cycle()

    (root / "source.txt").write_text("two\n")
    (root / "other.txt").write_text("changed\n")

    assert session.read_cycle()[0] == "fac: 2 files modified"


@pytest.mark.project("copy")
def test_an_unchanged_save_a_touch_and_facere_s_own_writes_start_no_cycle(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("copy")
    session.read_cycle()

    # Bytes, since text mode on Windows would save "one\r\n", a change.
    (root / "source.txt").write_bytes(b"one\n")
    (root / "source.txt").touch()
    (root / "other.txt").write_text("changed\n")

    # Had the first cycle's own output or either write to source.txt counted, the line would name it.
    assert session.read_cycle()[0] == "fac: other.txt modified"


@pytest.mark.project("copy")
def test_a_hand_edited_output_rebuilds(root: Path, watch: Callable[..., _Watch]) -> None:
    session = watch("copy")
    session.read_cycle()

    (root / "build" / "copy.txt").write_text("edited\n")

    assert session.read_cycle() == [
        "fac: build/copy.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "copy.txt").read_text() == "one\nother\n"


@pytest.mark.project("stop")
def test_a_change_during_a_cycle_stops_it_gracefully_and_the_next_cycle_finishes(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("slow")
    session.read_cycle()
    (root / "source.txt").write_text("wait\n")
    wait_for(root / "build" / "started")

    (root / "source.txt").write_text("two\n")

    assert session.read_cycle() == [
        "fac: source.txt modified",
        "Stopped after <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert session.read_cycle() == [
        "fac: source.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "slow.txt").read_text() == "two\n"


@pytest.mark.project("stop")
def test_a_change_during_the_first_cycle_stops_it(root: Path, watch: Callable[..., _Watch]) -> None:
    (root / "source.txt").write_text("wait\n")
    session = watch("slow")
    wait_for(root / "build" / "started")

    (root / "source.txt").write_text("two\n")

    assert session.read_cycle() == ["Stopped after <elapsed>. Executed 1 rule.", WATCHING]
    assert session.read_cycle() == [
        "fac: source.txt modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "slow.txt").read_text() == "two\n"


@pytest.mark.project("serve")
def test_a_change_restarts_a_named_task(root: Path, watch: Callable[..., _Watch]) -> None:
    session = watch("serve")
    starts = root / "build" / "starts.txt"
    _wait_for_text(starts, "one\n")

    (root / "source.txt").write_text("two\n")

    assert session.read_cycle()[-2:] == ["Stopped after <elapsed>.", WATCHING]
    assert session.read_line() == "fac: source.txt modified"
    _wait_for_text(starts, "one\ntwo\n")
    assert session.stop() == 143


@pytest.mark.project("args")
def test_each_cycle_runs_on_the_options_and_task_arguments_given(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("--out", "out", "echo", "--", "a", "b")
    assert session.read_cycle() == ["Finished in <elapsed>. Executed 1 task.", WATCHING]
    assert (root / "out" / "echo.txt").read_text() == "one\na b"

    (root / "source.txt").write_text("two\n")

    assert session.read_cycle() == [
        "fac: source.txt modified",
        "Finished in <elapsed>. Executed 1 task.",
        WATCHING,
    ]
    assert (root / "out" / "echo.txt").read_text() == "two\na b"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGHUP")
@pytest.mark.project("copy")
def test_a_hangup_ends_the_watch_by_the_signal_after_its_closing_line(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    assert sys.platform != "win32"
    session = watch("copy")
    session.read_cycle()

    session.process.send_signal(signal.SIGHUP)

    assert session.read_line() == "Interrupted after <elapsed>."
    assert session.process.wait(_DEADLINE_S) == -signal.SIGHUP


@pytest.mark.skipif(sys.platform != "win32", reason="console control events exist only on Windows")
@pytest.mark.project("serve")
def test_ctrl_c_ends_the_watch_and_its_cycle_on_windows(
    root: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    outcome = run_in_new_console(_CTRL_C_DRIVER, tmp_path_factory.mktemp("ctrl_c"), root)

    assert outcome["status"] == 130, outcome["stderr"]
    assert [is_running(pid) for pid in outcome["pids"]] == [False, False]
    # The cycle's lines, then the watch's own closing line.
    assert mask_elapsed(outcome["stderr"]) == (
        "fac.py:9:2: note: interrupted task 'serve'\n"
        "Interrupted after <elapsed>.\n"
        "Interrupted after <elapsed>.\n"
    )


@pytest.mark.project("copy")
def test_a_failed_collection_keeps_watching_and_recovers_once_fac_py_is_fixed(
    root: Path, watch: Callable[..., _Watch]
) -> None:
    session = watch("copy")
    session.read_cycle()
    edit(root / "fac.py", "def copy(", "def copy(:")
    assert session.read_cycle()[::3] == ["fac: fac.py modified", WATCHING]

    # What the last collected cycle read still starts a cycle.
    (root / "source.txt").write_text("two\n")
    assert session.read_cycle()[0] == "fac: source.txt modified"

    edit(root / "fac.py", "def copy(:", "def copy(")
    assert session.read_cycle() == [
        "fac: fac.py modified",
        "Finished in <elapsed>. Executed 1 rule.",
        WATCHING,
    ]
    assert (root / "build" / "copy.txt").read_text() == "two\nother\n"

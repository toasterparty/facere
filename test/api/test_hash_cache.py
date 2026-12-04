"""The hash cache trusts a file's stat to vouch for its content, except where the file changed too recently for the stat to show a later change, or lies on a file system whose timestamps prove nothing. An invocation that reaches every rule forgets the files it no longer reaches."""

import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from facere import _cache, _state

from ..helpers import Fac, state_dir, wait_for_later_change_time

EXECUTED_ONE = "Finished in <elapsed>. Executed 1 rule.\n"
UP_TO_DATE_ONE = "Finished in <elapsed>. No work to do. 1 output up to date.\n"
SETTLE_NS = 10_000_000_000

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="needs cp and /proc")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")


@pytest.fixture
def later_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every invocation 10 s after now, so every file the test wrote has settled."""
    clock = SimpleNamespace(time_ns=lambda: time.time_ns() + SETTLE_NS)
    monkeypatch.setattr("facere._cache.time", clock)


@pytest.fixture
def hashed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Return the path of each file read for its hash, in the order read."""
    paths: list[str] = []
    hash_file = _cache._hash_file

    def record_hash_file(path: str, mode: int) -> str:
        paths.append(path)
        return hash_file(path, mode)

    monkeypatch.setattr("facere._cache._hash_file", record_hash_file)
    return paths


@pytest.fixture
def blind_stats(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a stat show only a file's size, as a stat on a coarse file system shows an edit that keeps it."""

    def calc_stamp(_: str, info: os.stat_result) -> tuple[str, int]:
        return f"{info.st_size}", max(info.st_mtime_ns, info.st_ctime_ns)

    monkeypatch.setattr("facere._cache._calc_stamp", calc_stamp)


@pytest.mark.usefixtures("blind_stats")
@pytest.mark.project("copy")
def test_edit_the_stat_misses_soon_after_the_last_change_reruns_the_rule(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "a.txt").write_text("ho")

    assert fac().err == EXECUTED_ONE
    assert (root / "build" / "a.txt").read_text() == "ho"


@pytest.mark.usefixtures("blind_stats", "later_clock")
@pytest.mark.project("copy")
def test_settled_file_costs_a_stat_and_no_read(root: Path, fac: Fac) -> None:
    fac()
    (root / "a.txt").write_text("ho")

    assert fac().err == UP_TO_DATE_ONE


@linux_only
@pytest.mark.usefixtures("blind_stats", "later_clock")
@pytest.mark.project("copy")
def test_file_on_a_network_file_system_is_read_on_every_invocation(
    root: Path, fac: Fac, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sys.platform == "linux"
    device = os.stat(root).st_dev
    mount = f"36 25 {os.major(device)}:{os.minor(device)} / / rw - nfs4 server:/export rw\n"
    monkeypatch.setattr("facere._filesystem._read_mountinfo", lambda: mount)
    fac()
    (root / "a.txt").write_text("ho")

    assert fac().err == EXECUTED_ONE
    assert (root / "build" / "a.txt").read_text() == "ho"


@linux_only
@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("copy")
def test_same_size_replacement_keeping_the_old_mtime_reruns_the_rule(root: Path, fac: Fac) -> None:
    fac()
    older = root / "older.txt"
    older.write_text("ho")
    os.utime(older, ns=(0, os.stat(root / "a.txt").st_mtime_ns))
    wait_for_later_change_time(root / "a.txt")

    subprocess.run(["cp", "-p", older, root / "a.txt"], check=True)

    assert fac().err == EXECUTED_ONE
    assert (root / "build" / "a.txt").read_text() == "ho"


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("copy")
def test_output_edited_by_hand_after_it_settled_reruns_the_rule(root: Path, fac: Fac) -> None:
    fac()
    wait_for_later_change_time(root / "build" / "a.txt")
    (root / "build" / "a.txt").write_text("ho")

    assert fac().err == EXECUTED_ONE
    assert (root / "build" / "a.txt").read_text() == "hi"


@posix_only
@pytest.mark.project("linked_tree")
def test_links_in_an_input_tree_that_loop_or_dangle_hash_as_their_text(
    root: Path, fac: Fac
) -> None:
    os.symlink(".", root / "tree" / "loop")
    os.symlink("missing", root / "tree" / "dangling")
    assert fac().err == EXECUTED_ONE
    assert fac().err == UP_TO_DATE_ONE

    os.remove(root / "tree" / "dangling")
    os.symlink("elsewhere", root / "tree" / "dangling")

    assert fac().err == EXECUTED_ONE


@pytest.mark.project("linked_tree")
def test_edit_in_a_subdirectory_of_an_input_tree_reruns_the_rule(root: Path, fac: Fac) -> None:
    (root / "tree" / "sub").mkdir()
    (root / "tree" / "sub" / "b.txt").write_text("hi")
    assert fac().err == EXECUTED_ONE
    assert fac().err == UP_TO_DATE_ONE

    (root / "tree" / "sub" / "b.txt").write_text("ho")

    assert fac().err == EXECUTED_ONE


@posix_only
@pytest.mark.project("linked_tree")
def test_pipe_in_an_input_tree_counts_by_its_presence(root: Path, fac: Fac) -> None:
    assert sys.platform != "win32"
    os.mkfifo(root / "tree" / "pipe")
    assert fac().err == EXECUTED_ONE
    assert fac().err == UP_TO_DATE_ONE

    os.remove(root / "tree" / "pipe")

    assert fac().err == EXECUTED_ONE


@posix_only
@pytest.mark.project("pipe_input")
def test_pipe_named_as_an_input_counts_by_its_presence_and_is_never_opened(
    root: Path, fac: Fac
) -> None:
    assert sys.platform != "win32"
    os.mkfifo(root / "pipe")
    assert fac().err == EXECUTED_ONE
    assert fac().err == UP_TO_DATE_ONE

    os.remove(root / "pipe")
    (root / "pipe").write_text("now a file")

    assert fac().err == EXECUTED_ONE


@pytest.mark.project("regenerated")
def test_file_back_in_a_directory_output_after_a_regeneration_dropped_it_makes_the_rule_stale(
    root: Path, fac: Fac
) -> None:
    fac("generate")
    (root / "names.txt").write_text("version.h\n")
    fac()
    (root / "names.txt").write_text("version.h\nconfig.h\n")

    assert fac().err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert (root / "build" / "main.o").read_text() == "generated"


def _load_cached_paths(root: Path) -> list[str]:
    return sorted(_state.load_hashes(str(state_dir(root / "build") / "state.db")))


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("pruned")
def test_an_invocation_reaching_every_rule_forgets_the_hash_of_a_deleted_source(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "src" / "b.txt").unlink()

    fac()

    assert _load_cached_paths(root) == [
        "build/joined.txt",
        "build/other.txt",
        "other.txt",
        "src/a.txt",
    ]


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("pruned")
def test_an_invocation_reaching_some_rules_forgets_no_hash(root: Path, fac: Fac) -> None:
    fac()
    (root / "src" / "b.txt").unlink()

    fac("join")

    assert _load_cached_paths(root) == [
        "build/joined.txt",
        "build/other.txt",
        "other.txt",
        "src/a.txt",
        "src/b.txt",
    ]


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("pruned")
def test_a_no_op_after_an_invocation_that_forgot_hashes_reads_no_file(
    root: Path, fac: Fac, hashed: list[str]
) -> None:
    fac()
    (root / "src" / "b.txt").unlink()
    fac()
    hashed.clear()

    assert fac().err == "Finished in <elapsed>. No work to do. 2 outputs up to date.\n"
    assert hashed == []

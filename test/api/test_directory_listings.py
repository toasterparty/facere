"""The state caches each directory's listing against a stat of the directory, so a walk of a settled tree costs a stat per directory, while a directory that gained or lost an entry, or changed too recently for its stat to show a later change, is listed again."""

import os
import shutil
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from facere import _cache, _state
from facere._observed import calc_watch_key

from ..helpers import Fac, state_dir

EXECUTED_ONE = "Finished in <elapsed>. Executed 1 rule.\n"
HELLO_FAC_PY = 'import facere as fac\n\n\n@fac.task\ndef hello():\n    print("hello")\n'
SETTLE_NS = 10_000_000_000
TREE_DIRECTORIES = {".", "a", "a/b", "include"}

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="needs /proc")


@pytest.fixture
def later_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every invocation 10 s after now, so every directory the test changed has settled."""
    clock = SimpleNamespace(time_ns=lambda: time.time_ns() + SETTLE_NS)
    monkeypatch.setattr("facere._cache.time", clock)


@pytest.fixture
def blind_directory_stats(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a stat of a directory show nothing, as a stat on a coarse file system shows no entry added within its timer tick."""
    calc_stamp = _cache._calc_stamp

    def calc_blind_stamp(path: str, info: os.stat_result) -> tuple[str, int]:
        stamp, change_ns = calc_stamp(path, info)
        return ("directory" if stat.S_ISDIR(info.st_mode) else stamp), change_ns

    monkeypatch.setattr("facere._cache._calc_stamp", calc_blind_stamp)


def _load_directories(root: Path) -> set[str]:
    return set(_state.load_directories(str(state_dir(root / "build") / "state.db")))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("tree")
def test_a_fac_py_added_deep_in_a_settled_tree_loads(root: Path, fac: Fac) -> None:
    fac()
    assert _load_directories(root) == TREE_DIRECTORIES

    _write(root / "a" / "b" / "c" / "fac.py", HELLO_FAC_PY)

    assert fac("a.b.c.hello").out == "hello\n"


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("tree")
def test_a_file_added_deep_in_a_settled_tree_shadows_the_input_a_recipe_found(
    root: Path, fac: Fac
) -> None:
    fac()

    _write(root / "a" / "b" / "a.h", "shadow\n")

    assert fac().err == EXECUTED_ONE


@pytest.mark.usefixtures("blind_directory_stats", "later_clock")
@pytest.mark.project("tree")
def test_a_settled_directory_costs_a_stat_and_no_listing(root: Path, fac: Fac) -> None:
    fac()

    _write(root / "a" / "b" / "fac.py", HELLO_FAC_PY)

    result = fac("a.b.hello")
    assert result.status == 2
    assert "unknown target 'a.b.hello'" in result.err


@pytest.mark.usefixtures("blind_directory_stats")
@pytest.mark.project("tree")
def test_a_directory_listed_soon_after_it_changed_is_listed_again(root: Path, fac: Fac) -> None:
    fac()

    _write(root / "a" / "b" / "fac.py", HELLO_FAC_PY)

    assert fac("a.b.hello").out == "hello\n"


@linux_only
@pytest.mark.usefixtures("blind_directory_stats", "later_clock")
@pytest.mark.project("tree")
def test_a_directory_on_a_network_file_system_is_listed_on_every_invocation(
    root: Path, fac: Fac, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sys.platform == "linux"
    device = os.stat(root).st_dev
    mount = f"36 25 {os.major(device)}:{os.minor(device)} / / rw - nfs4 server:/export rw\n"
    monkeypatch.setattr("facere._filesystem._read_mountinfo", lambda: mount)
    fac()

    _write(root / "a" / "b" / "fac.py", HELLO_FAC_PY)

    assert fac("a.b.hello").out == "hello\n"


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("tree")
def test_a_removed_directory_loses_its_listing_with_every_directory_below_it(
    root: Path, fac: Fac
) -> None:
    fac()

    shutil.rmtree(root / "a")
    fac()

    assert _load_directories(root) == {".", "include"}


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("tree")
def test_a_directory_replaced_by_a_file_is_walked_no_more(root: Path, fac: Fac) -> None:
    _write(root / "a" / "b" / "fac.py", HELLO_FAC_PY)
    fac()
    assert _load_directories(root) == TREE_DIRECTORIES

    shutil.rmtree(root / "a" / "b")
    (root / "a" / "b").write_text("file\n")

    result = fac("a.b.hello")
    assert result.status == 2
    assert "unknown target 'a.b.hello'" in result.err
    fac()
    assert _load_directories(root) == {".", "a", "include"}


@posix_only
@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("tree")
def test_a_directory_replaced_by_a_link_is_walked_no_more(
    root: Path, fac: Fac, tmp_path_factory: pytest.TempPathFactory
) -> None:
    _write(root / "a" / "b" / "fac.py", HELLO_FAC_PY)
    fac()
    assert _load_directories(root) == TREE_DIRECTORIES

    elsewhere = tmp_path_factory.mktemp("elsewhere") / "b"
    shutil.move(root / "a" / "b", elsewhere)
    (root / "a" / "b").symlink_to(elsewhere, target_is_directory=True)

    result = fac("a.b.hello")
    assert result.status == 2
    assert "unknown target 'a.b.hello'" in result.err


@pytest.mark.usefixtures("later_clock")
@pytest.mark.project("tree")
def test_a_cycle_over_settled_listings_records_each_directory_walked_so_a_new_fac_py_in_one_starts_the_next(
    root: Path, fac: Fac
) -> None:
    fac()

    assert fac("--watched", "bundle").status == 0

    loaded = _state.load_observation(
        str(state_dir(root / "build") / "state.db"), calc_watch_key(["bundle"])
    )
    assert loaded is not None
    assert loaded[1].dirs == {
        ".": ("a", "build", "fac.py", "include", "listing.txt"),
        "a": ("b",),
        "a/b": ("notes.txt",),
        "include": ("a.h",),
    }

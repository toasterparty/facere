"""The state keeps each table as a blob and appends each write's changes to a log, which every read merges in and the end of an invocation folds into the blobs."""

import contextlib
import os
import pickle
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from facere import _state
from facere._cache import DirectoryListing, Entry, HashChanges, ListingChanges
from facere._diagnostics import override
from facere._engine import Trace

from ..helpers import Fac, state_dir

NO_CHANGES = HashChanges({}, frozenset())
APP = ("build/app",)
A_O = ("build/a.o",)
APP_RECORD = _state.Record(
    Trace(
        "d-app",
        (("build/a.o", "Fo"), ("build/b.o", "Fb")),
        (("build/app", "Fapp"),),
        (("include/a.h", "Fh"),),
    ),
    ("a.h",),
)
A_O_RECORD = _state.Record(
    Trace("d-a", (("src/a.c", "Fc"),), (("build/a.o", "Fo"),), (("include/a.h", "Fh"),)),
    ("a.h",),
)
APP_PARTS = (("code", "c0"), ("objects", "v1"), ("python", "y4"))
A_O_PARTS = (("code", "c1"), ("cflags", "v2"), ("python", "y4"))
ENTRY = Entry("1:2:3:4:5", "Fc", False)
SRC_LISTING = DirectoryListing("6:7:8:9:10", ("lib",), "a.c/b.c", ("link.c",), False)
STORE = _state.StoreRecord("Sstamp", {"virtual:rows/a": "Va", "virtual:rows/b": ""})
OBSERVATION = _state.Observation(
    {"fac.py": "Fabc", "gone.txt": _state.ABSENT},
    {"src": ("a.c", "b.c"), "include": "/digest"},
    frozenset({"build/app"}),
)


def _save_every_table(path: str) -> None:
    _state.save(
        path,
        [(APP, APP_RECORD, APP_PARTS), (A_O, A_O_RECORD, A_O_PARTS)],
        HashChanges({"src/a.c": ENTRY, "src/gone.c": ENTRY}, frozenset()),
    )
    _state.save_hashes(path, HashChanges({}, frozenset({"src/gone.c"})))
    _state.save_directories(
        path, ListingChanges({"src": SRC_LISTING, "src/gone": SRC_LISTING}, frozenset())
    )
    _state.save_directories(path, ListingChanges({}, frozenset({"src/gone"})))
    _state.save_moved(path, ("build/b.o",), _state.Unrecorded(("src/b.c",), None), NO_CHANGES)
    _state.save_stores(path, {"rows": STORE})
    _state.save_listing(path, frozenset({"src/a.c", "include/a.h"}))
    _state.save_declared(path, frozenset({"build/app", "build/a.o", "build/b.o"}))
    _state.save_observation(path, "app", "watched", OBSERVATION)


def _count_log_rows(path: str) -> int:
    with contextlib.closing(sqlite3.connect(path)) as connection:
        return int(connection.execute("SELECT count(*) FROM log").fetchone()[0])


def _replace_blob(path: str, name: str, data: bytes) -> None:
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE blobs SET data = ? WHERE name = ?", (data, name))


@pytest.mark.parametrize("is_folded", [False, True], ids=["logged", "folded"])
def test_every_table_round_trips(tmp_path: Path, is_folded: bool) -> None:
    path = str(tmp_path / "state.db")
    _save_every_table(path)
    if is_folded:
        _state.fold(path)

    assert _state.load(path) == _state.State(
        records={APP: APP_RECORD, A_O: A_O_RECORD},
        moved={("build/b.o",): _state.Unrecorded(("src/b.c",), None)},
        declared=frozenset({"build/app", "build/a.o", "build/b.o"}),
        listing=frozenset({"src/a.c", "include/a.h"}),
        hashes={"src/a.c": ENTRY},
        stores={"rows": STORE},
    )
    assert _state.load_parts(path) == {APP: APP_PARTS, A_O: A_O_PARTS}
    assert _state.load_hashes(path) == {"src/a.c": ENTRY}
    assert _state.load_directories(path) == {"src": SRC_LISTING}
    assert _state.load_observation(path, "app") == ("watched", OBSERVATION)


def test_a_records_output_hashes_load_in_the_order_of_its_key(tmp_path: Path) -> None:
    path = str(tmp_path / "state.db")
    key = ("build/a.h", "build/a.o")
    trace = Trace("d", (), (("build/a.o", "Fo"), ("build/a.h", "Fh")), ())

    _state.save(path, [(key, _state.Record(trace, ()), ())], NO_CHANGES)

    loaded = _state.load(path).records[key].trace
    assert loaded.outputs == (("build/a.h", "Fh"), ("build/a.o", "Fo"))


def test_a_log_left_unfolded_by_an_interrupted_invocation_reads_as_saved_until_a_fold_merges_it(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "state.db")
    _save_every_table(path)
    _state.fold(path)
    _state.remove(path, [A_O])
    _state.save_stores(path, {"other": _state.StoreRecord("", {})})

    logged = _state.load(path)
    _state.fold(path)

    assert logged.records == {APP: APP_RECORD}
    assert logged.stores == {"rows": STORE, "other": _state.StoreRecord("", {})}
    assert _state.load(path) == logged
    assert _state.load_parts(path) == {APP: APP_PARTS}


def test_a_fold_leaves_at_most_one_log_row_per_table(tmp_path: Path) -> None:
    path = str(tmp_path / "state.db")
    records = [
        ((f"build/{n}.o",), _state.Record(Trace("d", (), ((f"build/{n}.o", "Fo"),), ()), ()), ())
        for n in range(200)
    ]
    _state.save(path, records, NO_CHANGES)
    _state.fold(path)
    for n in range(3):
        _state.remove(path, [(f"build/{n}.o",)])

    _state.fold(path)

    assert _count_log_rows(path) <= 3
    assert len(_state.load(path).records) == 197


def test_a_state_of_schema_version_13_reads_as_empty_and_is_replaced_by_the_next_write(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "state.db")
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE records (outputs TEXT PRIMARY KEY, digest TEXT NOT NULL, inputs TEXT NOT NULL, output_hashes TEXT NOT NULL, added_inputs TEXT NOT NULL, added_names TEXT NOT NULL) WITHOUT ROWID"
        )
        connection.execute(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?)",
            ("build/a.o", "d-a", "src/a.c\0Fc", "Fo", "", ""),
        )
        connection.execute("PRAGMA user_version = 13")

    assert _state.load(path) == _state.State({}, {}, None, frozenset(), {}, {})

    _state.save(path, [(APP, APP_RECORD, APP_PARTS)], NO_CHANGES)

    assert _state.load(path).records == {APP: APP_RECORD}
    with contextlib.closing(sqlite3.connect(path)) as connection:
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        assert sorted(name for (name,) in tables) == ["blobs", "log"]


def test_a_state_of_schema_version_14_without_directory_listings_reads_as_empty_and_is_replaced_by_the_next_write(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "state.db")
    _state.save(path, [(APP, APP_RECORD, APP_PARTS)], HashChanges({"src/a.c": ENTRY}, frozenset()))
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA user_version = 14")

    assert _state.load(path) == _state.State({}, {}, None, frozenset(), {}, {})
    assert _state.load_directories(path) == {}

    _state.save_directories(path, ListingChanges({"src": SRC_LISTING}, frozenset()))

    assert _state.load_directories(path) == {"src": SRC_LISTING}
    assert _state.load(path).records == {}


def test_a_blob_that_cannot_be_decoded_reads_as_an_empty_state(tmp_path: Path) -> None:
    path = str(tmp_path / "state.db")
    _save_every_table(path)
    _state.fold(path)
    _replace_blob(path, "moved", b"\x80\x05garbage")

    assert _state.load(path) == _state.State({}, {}, None, frozenset(), {}, {})


def test_a_fold_saving_new_declared_outputs_empties_a_state_with_a_blob_that_cannot_be_decoded(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "state.db")
    _save_every_table(path)
    _state.fold(path)
    _replace_blob(path, "moved", b"\x80\x05garbage")
    _state.save_declared(path, frozenset({"build/app"}))

    _state.fold(path)
    _state.save(path, [(APP, APP_RECORD, APP_PARTS)], NO_CHANGES)

    assert _state.load(path).records == {APP: APP_RECORD}
    assert _state.load_hashes(path) == {}


class _Planted:
    """Makes a directory when unpickled, as a state crafted to run code would."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @override
    def __reduce__(self) -> tuple[Callable[[str], None], tuple[str]]:
        return os.mkdir, (str(self.path),)


def test_a_blob_naming_a_class_reads_as_an_empty_state_without_running_code(
    tmp_path: Path,
) -> None:
    path = str(tmp_path / "state.db")
    planted = tmp_path / "planted.txt"
    _save_every_table(path)
    _state.fold(path)
    _replace_blob(path, "records", pickle.dumps({APP: _Planted(planted)}, 5))

    assert _state.load(path).records == {}
    assert not planted.exists()


@pytest.mark.project("pair")
def test_an_invocation_reads_what_a_cut_short_one_left_in_the_log_and_folds_it(
    root: Path, fac: Fac
) -> None:
    fac()
    path = str(state_dir(root / "build") / "state.db")
    _state.remove(path, [("build/a.txt",)])

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 1 rule. 1 output up to date.\n"
    assert _count_log_rows(path) == 0


@pytest.mark.project("pair")
def test_a_state_with_a_blob_that_cannot_be_decoded_is_emptied_by_the_build_that_reads_it_as_lost(
    root: Path, fac: Fac
) -> None:
    fac()
    path = str(state_dir(root / "build") / "state.db")
    _replace_blob(path, "hashes", b"\x80\x05garbage")

    first = fac()
    second = fac()
    third = fac()

    assert first.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert second.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert third.err == "Finished in <elapsed>. No work to do. 2 outputs up to date.\n"

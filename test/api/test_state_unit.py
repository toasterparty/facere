"""The state keeps why a rule has no record, and each record's fingerprint parts, across invocations."""

import sqlite3
from pathlib import Path
from typing import Any

from facere import _state
from facere._cache import HashChanges
from facere._engine import Trace

KEY = ("build/a.o",)
NO_CHANGES = HashChanges({}, frozenset())
RECORD = _state.Record(Trace("digest", (("src/a.c", "Fa"),), (("build/a.o", "Fo"),), ()), ())
PARTS = (("code", "c0"), ("cflags", "v1"), ("env", "e2"), ("epoch", "p3"), ("python", "y4"))


def _fetch_moved(path: Path) -> list[Any]:
    with sqlite3.connect(path) as connection:
        return connection.execute("SELECT outputs, paths, shadowed_by FROM moved").fetchall()


def test_inputs_that_moved_and_the_file_that_shadowed_one_round_trip_in_columns_of_their_own(
    tmp_path: Path,
) -> None:
    path = tmp_path / "state.db"
    unrecorded = _state.Unrecorded(("src/a.c", "src/b.c"), "include/a.h")

    _state.save_moved(str(path), KEY, unrecorded, NO_CHANGES)

    assert _state.load(str(path)).moved == {KEY: unrecorded}
    assert _fetch_moved(path) == [("build/a.o", "src/a.c\0src/b.c", "include/a.h")]


def test_no_shadowing_file_is_null(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    unrecorded = _state.Unrecorded(("src/a.c",), None)

    _state.save_moved(str(path), KEY, unrecorded, NO_CHANGES)

    assert _state.load(str(path)).moved == {KEY: unrecorded}
    assert _fetch_moved(path) == [("build/a.o", "src/a.c", None)]


def test_a_record_dropped_for_a_shadowing_file_keeps_that_file_alone(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    _state.save(str(path), KEY, RECORD, PARTS, NO_CHANGES)

    _state.remove_shadowed(str(path), {KEY: "include/a.h"})

    state = _state.load(str(path))
    assert state.records == {}
    assert state.moved == {KEY: _state.Unrecorded((), "include/a.h")}
    assert _state.load_parts(str(path)) == {}


def test_a_records_fingerprint_parts_round_trip_and_go_with_it(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    _state.save(str(path), KEY, RECORD, PARTS, NO_CHANGES)

    assert _state.load(str(path)).records == {KEY: RECORD}
    assert _state.load_parts(str(path)) == {KEY: PARTS}

    _state.remove(str(path), [KEY])

    assert _state.load_parts(str(path)) == {}

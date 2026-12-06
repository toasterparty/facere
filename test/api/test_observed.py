"""A cycle of a watch, which `fac --watch` runs as `fac --watched`, records in the state what it observed, which the watch polls for a change."""

from pathlib import Path

import pytest

from facere import _state
from facere._cache import HashCache, fetch_file_stamp
from facere._observed import MAX_RECORDED_ENTRIES, Observed, calc_watch_key
from facere._state import ABSENT

from ..helpers import Fac, edit, state_dir


def _load(root: Path, *targets: str) -> _state.Observation:
    loaded = _state.load_observation(
        str(state_dir(root / "build") / "state.db"), calc_watch_key(list(targets))
    )
    assert loaded is not None
    return loaded[1]


@pytest.mark.project("kinds")
def test_a_cycle_records_what_collection_loaded_read_and_listed_what_it_hashed_and_its_tasks_inputs(
    root: Path, fac: Fac
) -> None:
    assert fac("--watched", "app", "serve").status == 0

    observation = _load(root, "app", "serve")
    assert sorted(observation.files) == [
        "build/app",
        "fac.py",
        "greeting.txt",
        "lib.py",
        "notes.txt",
        "site/index.html",
        "src/a.c",
        "src/b.c",
    ]
    assert sorted(observation.dirs) == [".", "site", "src"]
    assert observation.dirs["site"] == ("index.html",)
    assert observation.outputs == {"build/app"}


@pytest.mark.project("kinds")
def test_a_directory_of_more_entries_than_the_record_keeps_is_recorded_as_a_digest(
    root: Path, fac: Fac
) -> None:
    for index in range(MAX_RECORDED_ENTRIES):
        (root / "site" / f"{index}.html").write_text("")

    assert fac("--watched", "app", "serve").status == 0

    observation = _load(root, "app", "serve")
    assert observation.dirs["src"] == ("a.c", "b.c")
    site = observation.dirs["site"]
    assert isinstance(site, str) and site.startswith("/")


@pytest.mark.project("kinds")
def test_an_invocation_outside_a_watch_records_nothing(root: Path, fac: Fac) -> None:
    assert fac("app").status == 0

    state = str(state_dir(root / "build") / "state.db")
    assert _state.load_observation(state, calc_watch_key(["app"])) is None


@pytest.mark.project("kinds")
def test_each_watch_keeps_its_own_record_on_one_output_directory(root: Path, fac: Fac) -> None:
    fac("--watched", "app")
    fac("--watched", "serve")

    assert "notes.txt" not in _load(root, "app").files
    assert "notes.txt" in _load(root, "serve").files


@pytest.mark.project("kinds")
def test_a_failed_collection_keeps_what_the_last_collected_cycle_observed_with_what_it_tried_to_load(
    root: Path, fac: Fac
) -> None:
    fac("--watched", "app")
    collected = _load(root, "app")
    edit(root / "lib.py", "def join(texts):", "def join(texts)")

    assert fac("--watched", "app").status == 2

    observation = _load(root, "app")
    assert observation.files.keys() == collected.files.keys()
    assert observation.files["lib.py"] != collected.files["lib.py"]
    assert observation.files["fac.py"] == collected.files["fac.py"]


@pytest.mark.project("kinds")
def test_a_missing_input_that_fails_collection_is_recorded_as_absent(root: Path, fac: Fac) -> None:
    (root / "notes.txt").unlink()

    assert fac("--watched", "serve").status == 2

    assert _load(root, "serve").files["notes.txt"] == ABSENT


@pytest.mark.project("two_files")
def test_a_cycle_records_each_directory_the_walk_for_fac_py_files_listed_and_each_it_loaded(
    root: Path, fac: Fac
) -> None:
    assert fac("--watched", "lib.test").status == 0

    observation = _load(root, "lib.test")
    assert observation.dirs["lib"] == ("a.c", "fac.py")
    assert {"fac.py", "lib/fac.py"} <= observation.files.keys()


@pytest.mark.project("failing")
def test_the_outputs_of_a_failed_rule_are_left_out(root: Path, fac: Fac) -> None:
    assert fac("--watched", "-k", "half", "whole").status == 1

    observation = _load(root, "half", "whole")
    assert sorted(observation.files) == ["build/whole.txt", "fac.py", "source.txt"]
    assert observation.outputs == {"build/whole.txt"}


def test_a_file_collection_read_that_changed_stays_changed_when_a_later_batch_finds_it_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data.txt"
    data.write_text("one\n")
    observed = Observed(["app"])
    observed.reads["data.txt"] = fetch_file_stamp(str(data))
    data.write_text("changed\n")
    observed.add_session(HashCache({}), (), (), ())
    changed = observed.files["data.txt"]
    assert changed != ABSENT
    data.unlink()

    observed.add_session(HashCache({}), ("data.txt",), (), ())

    assert observed.files == {"data.txt": changed}


def test_a_saved_observation_loads_as_it_was_saved_under_its_targets_alone(
    tmp_path: Path,
) -> None:
    state = str(tmp_path / "state.db")
    observation = _state.Observation(
        {"fac.py": "Fabc", "gone.txt": ABSENT},
        {"empty": (), "include": "/digest", "src": ("a.c", "b.c")},
        frozenset({"build/app"}),
    )

    _state.save_observation(state, "app", "digest", observation)

    assert _state.load_observation(state, "app") == ("digest", observation)
    assert _state.fetch_observation_digest(state, "app") == "digest"
    assert _state.load_observation(state, "serve") is None
    assert _state.fetch_observation_digest(state, "serve") is None


def test_saving_an_observation_drops_those_of_other_watches_unsaved_for_30_days(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = str(tmp_path / "state.db")
    observation = _state.Observation({"fac.py": "Fabc"}, {}, frozenset())
    day_ns = 24 * 60 * 60 * 10**9

    def save_on_day(day: int, targets: str) -> None:
        monkeypatch.setattr(_state.time, "time_ns", lambda: day * day_ns)
        _state.save_observation(state, targets, targets, observation)

    save_on_day(100, "old")
    save_on_day(101, "recent")
    save_on_day(130, "app")
    save_on_day(131, "app")

    assert _state.fetch_observation_digest(state, "old") is None
    assert _state.fetch_observation_digest(state, "recent") == "recent"
    assert _state.fetch_observation_digest(state, "app") == "app"


def test_no_observation_loads_from_a_missing_or_unreadable_state(tmp_path: Path) -> None:
    missing = str(tmp_path / "missing.db")
    unreadable = tmp_path / "unreadable.db"
    unreadable.write_text("not a database")

    assert _state.load_observation(missing, "app") is None
    assert _state.fetch_observation_digest(missing, "app") is None
    assert _state.load_observation(str(unreadable), "app") is None
    assert _state.fetch_observation_digest(str(unreadable), "app") is None

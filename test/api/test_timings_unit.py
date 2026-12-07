"""How --timings counts phases nested in one another, against a clock the test controls."""

import json
from types import SimpleNamespace

import pytest

from facere._timings import Timings


def test_a_phase_counts_its_time_less_every_phase_nested_in_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # decide opens at 0, records at 1, and state at 2. state closes at 5, records at 7, and
    # decide at 10, and the report is read at 12.
    readings = iter([0.0, 1.0, 2.0, 5.0, 7.0, 10.0, 12.0])
    monkeypatch.setattr(
        "facere._timings.time", SimpleNamespace(perf_counter=lambda: next(readings))
    )
    timings = Timings(0.0, None)

    with timings.timing("decide"), timings.timing("records"), timings.timing("state"):
        pass
    report = json.loads(timings.format_json())

    assert report["total_ms"] == 12000.0
    assert {phase: ms for phase, ms in report["phases_ms"].items() if ms} == {
        "state": 3000.0,
        "records": 3000.0,
        "decide": 4000.0,
        "rest": 2000.0,
    }

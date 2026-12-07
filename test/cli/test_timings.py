"""--timings, run as `python -m facere` in a subprocess, so the interpreter's start and Facere's imports are its own."""

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from ..helpers import run_fac

_PHASES = [
    "start",
    "import",
    "arguments",
    "enter",
    "lock",
    "walk",
    "load",
    "parse",
    "define",
    "validate",
    "fingerprint",
    "state",
    "records",
    "hash",
    "decide",
    "execute",
    "commit",
    "damage",
    "rest",
]


def _mask_ms(text: str) -> str:
    """Replace each duration, with the padding aligning it, by ` <ms>`, so a test can assert the layout as a literal."""
    return re.sub(r" +-?\d+\.\d ms", " <ms>", text)


def _parse_json_report(err: str) -> dict[str, Any]:
    (line,) = [line for line in err.splitlines() if line.startswith("{")]
    return json.loads(line)


@pytest.mark.project("one")
def test_timings_prints_each_phase_then_what_executed_before_the_closing_line(root: Path) -> None:
    result = run_fac(root, "--timings")

    assert result.status == 0, result.err
    assert result.out == ""
    assert _mask_ms(result.err).splitlines() == [
        "fac: timings, <ms> in all:",
        " <ms>  start        interpreter start, as CPU time before Facere's first import",
        " <ms>  import       Facere's imports",
        " <ms>  arguments    parsing the command line",
        " <ms>  enter        entering the root: working directory, import path, and import caches",
        " <ms>  lock         taking the output directory's lock",
        " <ms>  walk         finding the fac.py files",
        " <ms>  load         executing the fac.py files",
        " <ms>  fac.py, slowest imports: import helper <ms>",
        " <ms>  parse        parsing the project's own Python sources",
        " <ms>  define       defining rules and tasks from what the fac.py files declared",
        " <ms>  validate     validating names, inputs, and outputs, and building the graph",
        " <ms>  fingerprint  hashing syntax trees and values",
        " <ms>  state        reading the state",
        " <ms>  records      matching records to rules and giving the engine their traces",
        " <ms>  hash         stats and hashes on the main thread; on any thread, 1 path stat'd and 1 file hashed in all",
        " <ms>  decide       deciding which rules are stale",
        " <ms>  execute      waiting on the rules and tasks executing",
        " <ms>  commit       writing values to stores and saving the state",
        " <ms>  damage       checking that what was built was left intact",
        " <ms>  rest         everything else, freeing memory and printing included",
        "  executed, 1 in all, slowest first:",
        " <ms>  rule 'copy' (build/a.txt)",
        "  critical path, <ms>, first to last:",
        " <ms>  rule 'copy' (build/a.txt)",
        "Finished in <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("chain")
def test_timings_json_reports_each_execution_and_the_chain_the_build_waited_on(
    root: Path,
) -> None:
    result = run_fac(root, "--timings", "--json")

    assert result.status == 0, result.err
    assert result.out == "a\n"
    assert result.err.splitlines()[-1] == "Finished in <elapsed>. Executed 1 task and 2 rules."
    report = _parse_json_report(result.err)
    assert list(report) == [
        "total_ms",
        "phases_ms",
        "fac_pys",
        "hash_cache",
        "executed",
        "critical_path",
    ]
    phases = report["phases_ms"]
    assert list(phases) == _PHASES
    assert report["total_ms"] == pytest.approx(sum(phases.values()), abs=0.01)
    assert [
        (load["path"], [entry["import"] for entry in load["imports"]]) for load in report["fac_pys"]
    ] == [("fac.py", ["import helper"])]
    assert report["hash_cache"] == {"paths": 2, "hashed": 2}
    executed = report["executed"]
    assert [(entry["id"], entry["kind"]) for entry in executed] == [
        ("build/a.txt", "rule"),
        ("build/b.txt", "rule"),
        ("show", "task"),
    ]
    assert all(entry["ms"] >= 0 and entry["start_ms"] > 0 for entry in executed)
    assert report["critical_path"] == ["build/a.txt", "build/b.txt", "show"]


@pytest.mark.project("chain")
def test_timings_of_a_no_op_names_nothing_executed(root: Path) -> None:
    assert run_fac(root, "build/b.txt").status == 0

    result = run_fac(root, "--timings", "--json", "build/b.txt")

    assert result.status == 0, result.err
    report = _parse_json_report(result.err)
    assert report["executed"] == []
    assert report["critical_path"] == []
    assert _mask_ms(run_fac(root, "--timings", "build/b.txt").err).splitlines()[-3:] == [
        "  executed: nothing",
        "  critical path: nothing executed",
        "Finished in <elapsed>. No work to do. 2 outputs up to date.",
    ]


@pytest.mark.project("fail")
def test_timings_still_reports_a_failed_build(root: Path) -> None:
    result = run_fac(root, "--timings", "--json")

    assert result.status == 1
    report = _parse_json_report(result.err)
    assert [(entry["id"], entry["kind"]) for entry in report["executed"]] == [
        ("build/a.txt", "rule")
    ]
    assert result.err.splitlines()[-1].startswith("Failed after")


@pytest.mark.project("chain")
def test_json_with_list_and_timings_prints_the_listing_on_stdout_and_the_timings_on_stderr(
    root: Path,
) -> None:
    result = run_fac(root, "--list", "--json", "--timings")

    assert result.status == 0, result.err
    listing = json.loads(result.out)
    assert [record["id"] for record in listing["records"]] == [
        "build/a.txt",
        "build/b.txt",
        "show",
    ]
    report = _parse_json_report(result.err)
    assert report["executed"] == []


@pytest.mark.parametrize("mode", [(), ("--inputs", "show"), ("--outputs", "show")])
def test_json_without_list_check_or_timings_is_an_error(tmp_path: Path, mode: tuple[str]) -> None:
    result = run_fac(tmp_path, "--json", *mode)

    assert result.status == 2
    assert "--json" in result.err


@pytest.mark.project("hook")
def test_only_timings_hooks_the_imports_of_a_fac_py(root: Path) -> None:
    assert run_fac(root).out == "import hooked: False\n"
    assert run_fac(root, "--timings").out == "import hooked: True\n"


@pytest.mark.project("one")
def test_an_invocation_without_timings_imports_none_of_it(root: Path) -> None:
    check = "import sys, facere; facere.main(['-q']); print('facere._timings' in sys.modules)"

    completed = subprocess.run(
        [sys.executable, "-c", check], cwd=root, capture_output=True, text=True, check=False
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "False\n"

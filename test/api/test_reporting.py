"""What fac prints: each rule's output whole and unaltered, at most 3 lines of its own on success, failures led by the command, and a closing line whatever happened."""

from pathlib import Path
from types import SimpleNamespace

import pytest

import facere

from ..helpers import Fac


@pytest.mark.project("echo")
def test_successful_command_output_is_printed_whole(fac: Fac) -> None:
    result = fac()

    assert result == (0, "out\n", "err\nFinished in <elapsed>. Executed 1 rule.\n")


@pytest.mark.project("echo")
def test_quiet_flag_hides_successful_command_output(fac: Fac) -> None:
    result = fac("-q")

    assert result == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")


@pytest.mark.project("echo")
def test_quiet_argument_hides_successful_command_output(fac: Fac) -> None:
    result = fac("quiet_echo")

    assert result == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")


@pytest.mark.project("console_default")
def test_project_console_default_hides_a_rules_successful_command_output(fac: Fac) -> None:
    result = fac()

    assert result == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")


@pytest.mark.project("console_default")
def test_command_console_overrides_the_project_default(fac: Fac) -> None:
    result = fac("overridden")

    assert result == (0, "overridden\n", "Finished in <elapsed>. Executed 1 rule.\n")


@pytest.mark.project("console_default")
def test_project_console_default_leaves_a_tasks_commands_live(fac: Fac) -> None:
    result = fac("live")

    assert result.status == 0, result.err
    assert result.out == "live\n"


@pytest.mark.project("quiet_task")
def test_quiet_flag_hides_a_tasks_captured_command_and_shows_its_live_one(fac: Fac) -> None:
    assert fac().out == "live\ncaptured\n"
    assert fac("-q").out == "live\n"


@pytest.mark.project("echo")
def test_failed_command_leads_with_the_command_and_its_output_then_names_the_rule(fac: Fac) -> None:
    result = fac("-q", "failing_echo")

    assert result.status == 1
    assert result.out == "out\n"
    lines = result.err.splitlines()
    assert lines[0].startswith("fac: command exited with status 3: ")
    assert lines[0].endswith(" echo.py 3")
    assert lines[1:] == [
        "err",
        "fac.py:18:2: error: rule 'failing_echo' (build/failing.txt) failed",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("echo")
def test_failed_command_given_a_directory_frames_its_output_with_that_directory(
    root: Path, fac: Fac
) -> None:
    result = fac("-q", "failing_echo_in_root")

    assert result.status == 1
    assert result.out == "out\n"
    lines = result.err.splitlines()
    assert lines[0].startswith("fac: command exited with status 3: ")
    assert lines[1:] == [
        f"fac: Entering directory '{root}'",
        "err",
        f"fac: Leaving directory '{root}'",
        "fac.py:24:2: error: rule 'failing_echo_in_root' (build/root.txt) failed",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("assertion")
def test_failed_recipe_prints_its_traceback_then_names_the_rule(fac: Fac) -> None:
    result = fac()

    assert result.status == 1
    lines = result.err.splitlines()
    assert lines[0] == "Traceback (most recent call last):"
    assert '    assert 1 + 1 == 3, "arithmetic"' in lines
    assert lines[-3:] == [
        "AssertionError: arithmetic",
        "fac.py:4:2: error: rule 'check' (build/checked.txt) failed",
        "Failed after <elapsed>.",
    ]
    assert "_build.py" not in result.err


@pytest.mark.project("file_under_file")
def test_error_on_a_rule_path_fails_the_rule_naming_it(fac: Fac) -> None:
    result = fac("-j1", "file", "nested")

    assert result.status == 1
    line, closing = result.err.splitlines()
    assert line.startswith("fac.py:9:2: error: rule 'nested' (build/x/y) failed: ")
    assert line.endswith(" 'build/x'")
    assert closing == "Failed after <elapsed>. Executed 1 task."


@pytest.mark.project("fail_then_touch")
def test_first_failure_starts_no_rule_after_it(root: Path, fac: Fac) -> None:
    result = fac("-j1", "fail", "after")

    assert result.status == 1
    assert not (root / "build" / "b.txt").exists()


@pytest.mark.project("fail_then_touch")
def test_keep_going_builds_what_does_not_depend_on_the_failure(root: Path, fac: Fac) -> None:
    result = fac("-j1", "-k", "fail", "after", "downstream")

    assert result.status == 1
    assert result.err.splitlines()[-2:] == [
        "fac.py:4:2: error: rule 'fail' (build/a.txt) failed",
        "Failed after <elapsed>. Executed 1 rule.",
    ]
    assert (root / "build" / "b.txt").exists()
    assert not (root / "build" / "c.txt").exists()


@pytest.mark.project("many_rules")
def test_success_prints_at_most_three_lines_of_its_own(fac: Fac) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.out == ""
    assert result.err.splitlines() == ["Finished in <elapsed>. Executed 20 rules."]


@pytest.mark.project("echo")
def test_elapsed_time_names_hours_and_minutes_once_past_them(
    root: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The command line's entry, then the invocation's start and end.
    readings = iter([0.0, 0.0, 3725.3])
    monkeypatch.setattr("facere._cli.time", SimpleNamespace(perf_counter=lambda: next(readings)))
    monkeypatch.chdir(root)

    assert facere.main(["-q"]) == 0

    assert capfd.readouterr().err == "Finished in 1hr 2min 5.3s. Executed 1 rule.\n"


@pytest.mark.project("echo")
def test_elapsed_time_under_a_minute_shows_seconds_only(
    root: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    readings = iter([0.0, 0.0, 13.3])
    monkeypatch.setattr("facere._cli.time", SimpleNamespace(perf_counter=lambda: next(readings)))
    monkeypatch.chdir(root)

    assert facere.main(["-q"]) == 0

    assert capfd.readouterr().err == "Finished in 13.3s. Executed 1 rule.\n"


@pytest.mark.project("echo")
def test_elapsed_time_under_a_second_shows_milliseconds(
    root: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    readings = iter([0.0, 0.0, 0.523])
    monkeypatch.setattr("facere._cli.time", SimpleNamespace(perf_counter=lambda: next(readings)))
    monkeypatch.chdir(root)

    assert facere.main(["-q"]) == 0

    assert capfd.readouterr().err == "Finished in 523ms. Executed 1 rule.\n"

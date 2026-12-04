"""Groups: fac.group and scope.group name a set of targets, resolved from the calling fac.py's directory scope."""

from pathlib import Path

import pytest

from ..helpers import Fac


def _list_files(directory: Path) -> list[str]:
    """Return the files under `directory` but Facere's state, relative to it with /."""
    return sorted(
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*")
        if path.is_file() and ".fac" not in path.relative_to(directory).parts
    )


@pytest.mark.project("all")
def test_a_default_group_of_patterns_makes_a_bare_fac_build_every_configuration(
    root: Path, fac: Fac
) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 4 rules.\n"
    assert _list_files(root / "build") == [
        "debug/client/app.txt",
        "debug/server/app.txt",
        "release/client/app.txt",
        "release/server/app.txt",
    ]


@pytest.mark.project("lib_relative")
def test_a_groups_names_resolve_in_its_fac_pys_directory_scope_and_double_colon_from_the_root(
    root: Path, fac: Fac
) -> None:
    result = fac("lib.check")

    assert result.status == 0, result.err
    assert result.out == "lib test\n"
    assert _list_files(root / "build") == ["x.txt"]


@pytest.mark.project("lib_relative")
def test_a_group_in_a_directory_giving_no_name_part_answers_through_double_colon(
    root: Path, fac: Fac
) -> None:
    result = fac("my.lib/fac.py::both")

    assert result.status == 0, result.err
    assert result.out == "root test\n"
    assert _list_files(root / "build") == ["y.txt"]


@pytest.mark.project("nested")
def test_a_scope_group_answers_within_its_scope(root: Path, fac: Fac) -> None:
    result = fac("release.ci")

    assert result.status == 0, result.err
    assert result.out == "test\n"
    assert _list_files(root / "build") == ["release/app.txt"]


@pytest.mark.project("nested")
def test_a_default_group_is_what_its_scope_builds(root: Path, fac: Fac) -> None:
    result = fac("release")

    assert result.status == 0, result.err
    assert result.out == "test\n"
    assert _list_files(root / "build") == ["release/app.txt"]


@pytest.mark.project("nested")
def test_a_scope_groups_targets_resolve_in_the_directory_scope_not_the_value_scope(
    root: Path, fac: Fac
) -> None:
    result = fac("release.cross")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["debug/app.txt"]


@pytest.mark.project("nested")
def test_a_group_naming_a_group_builds_what_both_name(root: Path, fac: Fac) -> None:
    result = fac("everything")

    assert result.status == 0, result.err
    assert result.out == "test\n"
    assert _list_files(root / "build") == ["debug/app.txt", "release/app.txt"]


@pytest.mark.project("nested")
def test_a_definition_two_targets_of_a_group_reach_executes_once(fac: Fac) -> None:
    result = fac("twice")

    assert result.status == 0, result.err
    assert result.out == "test\n"
    assert result.err == "Finished in <elapsed>. Executed 1 task and 1 rule.\n"


@pytest.mark.project("task_order")
def test_a_group_naming_a_rule_a_task_and_a_rule_builds_them_in_that_order(
    root: Path, fac: Fac
) -> None:
    result = fac("ordered")

    assert result.status == 0, result.err
    assert result.out == "a: True, b: False\n"
    assert _list_files(root / "build") == ["a.txt", "b.txt"]


@pytest.mark.project("errors")
def test_a_target_resolving_to_nothing_and_a_cycle_fail_at_the_groups_lines(
    root: Path, fac: Fac
) -> None:
    result = fac("x")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:5:1: error: group 'c' names the target 'nope', which resolves to nothing",
        "fac.py:3:1: error: group cycle: a -> b -> a",
        "fac.py:3:1: note: group 'a' names 'b'",
        "fac.py:4:1: note: group 'b' names 'a'",
        "Failed after <elapsed>.",
    ]
    assert not (root / "build" / "x.txt").exists()


@pytest.mark.project("clashes")
def test_a_group_named_as_a_rule_a_scope_or_another_group_fails(fac: Fac) -> None:
    result = fac("x")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:3:1: error: group 'x' is named as rule 'x' (build/x.txt)",
        "fac.py:9:2: note: rule 'x' (build/x.txt) is defined here",
        "fac.py:4:1: error: group 'release' is named as a scope",
        "fac.py:14:2: note: rule 'release.y' (build/y.txt) lies in the scope release",
        "fac.py:6:1: error: group 'ci' is declared twice",
        "fac.py:5:1: note: group 'ci' is declared here",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("default_conflict")
def test_a_scope_group_and_a_rule_disagreeing_on_the_scopes_default_fail(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:3:1: error: fac.Scope values named release disagree on default=",
        "fac.py:6:2: note: rule 'release.x' (build/x.txt) holds one given default=False",
        "fac.py:3:1: note: group 'release.ci' holds one given default=True",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("bad_calls")
def test_fac_group_rejects_bad_arguments_and_a_call_after_loading(fac: Fac) -> None:
    result = fac("late")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        "ValueError: fac.group takes a name of one or more letters, digits, _, and -, not 'a.b'",
        "ValueError: fac.group takes one or more targets to name",
        "ValueError: fac.group takes each target as a non-empty str, not ''",
        "ValueError: fac.group takes targets as written on the command line, and 'PORT=1' sets a variable",
        "TypeError: fac.group takes default=True or default=False, not 'yes'",
        "RuntimeError: fac.group works only while a fac.py loads, since a group made later joins no graph",
    ]


@pytest.mark.project("bad_target")
def test_a_group_target_the_command_line_would_reject_fails_at_its_line(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == "fac.py:3:1: error: loading fac.py raised ValueError"
    assert "ValueError: fac.group takes targets as written on the command line" in result.err

"""The query modes: --list prints what the project defines, or what targets resolve to, and executes no recipe."""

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


@pytest.mark.project("scopes")
def test_list_prints_each_name_in_definition_order_then_each_group(fac: Fac) -> None:
    result = fac("--list")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        "debug.app",
        "release.app",
        "page (2 rules)",
        "ops.first (default)",
        "ops.mid (default)",
        "ops.second (default)",
        "lib.a (default)  Write a.",
        "lib.b",
        "lib.test -- ARGS  Run the tests.",
        "my.lib/fac.py::x",
        "my.lib/fac.py::release.y",
        "tools.gen",
        "tools.debug.cc",
        "tools.release.cc",
        "tools.check",
        "ci = lib.test '*.release'",
    ]
    assert result.err == "Finished in <elapsed>.\n"


@pytest.mark.project("all")
def test_list_marks_a_default_group(fac: Fac) -> None:
    result = fac("--list")

    assert result.status == 0, result.err
    assert "all (default) = '*.debug' '*.release'" in result.out.splitlines()


@pytest.mark.project("all")
def test_list_given_targets_prints_what_each_resolves_to(fac: Fac) -> None:
    result = fac("--list", "all", "docs")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        "all:",
        "  client.debug.app (build/debug/client/app.txt)",
        "  server.debug.app (build/debug/server/app.txt)",
        "  client.release.app (build/release/client/app.txt)",
        "  server.release.app (build/release/server/app.txt)",
        "docs:",
        "  docs (build/docs.txt)",
    ]


@pytest.mark.project("scopes")
def test_list_executes_no_recipe_of_a_rule_or_a_task(root: Path, fac: Fac) -> None:
    result = fac("--list", "ops", "-j", "2", "-k", "-q", "-v")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        "ops:",
        "  ops.first",
        "  ops.mid (build/mid.txt)",
        "  ops.second",
    ]
    assert _list_files(root / "build") == []


@pytest.mark.project("scopes")
def test_list_of_an_unknown_target_fails_as_a_build_does(fac: Fac) -> None:
    result = fac("--list", "nope")

    assert result.status == 2
    assert result.out == ""
    assert result.err.splitlines()[0] == "fac: error: unknown target 'nope'"


@pytest.mark.project("broken")
def test_list_fails_on_a_collection_error_as_a_build_does(fac: Fac) -> None:
    result = fac("--list")

    assert result.status == 2
    assert result.out == ""
    assert result.err.splitlines() == [
        "fac.py:3:1: error: group 'ci' names the target 'nope', which resolves to nothing",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("scopes")
@pytest.mark.parametrize(
    "args",
    [["--list", "--watch"], ["--list", "lib", "--", "a"]],
    ids=["watch", "task-args"],
)
def test_list_with_watch_or_task_arguments_fails_before_loading(
    root: Path, fac: Fac, args: list[str]
) -> None:
    result = fac(*args)

    assert result.status == 2
    assert result.out == ""
    assert "fac: error: --list " in result.err
    assert not (root / "build").exists()


@pytest.mark.project("paths")
def test_inputs_prints_the_declared_inputs_then_those_the_last_execution_reported(
    root: Path, fac: Fac
) -> None:
    unbuilt = fac("--inputs", "compile")
    fac("compile")
    built = fac("--inputs", "compile")

    assert unbuilt.status == 0, unbuilt.err
    assert unbuilt.out.splitlines() == [str(root / "src" / "a.c"), str(root / "build" / "gen.h")]
    assert unbuilt.err == "Finished in <elapsed>.\n"
    assert built.out.splitlines() == [
        str(root / "src" / "a.c"),
        str(root / "build" / "gen.h"),
        str(root / "src" / "a.h"),
    ]


@pytest.mark.project("paths")
def test_outputs_prints_a_file_stores_path_once_and_nothing_for_another_stores_virtual_output(
    root: Path, fac: Fac
) -> None:
    result = fac("--outputs", "row", "count", "note")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        str(root / "build" / "rows.txt"),
        str(root / "build" / "count.txt"),
        str(root / "build" / "note.log"),
    ]


@pytest.mark.project("paths")
def test_inputs_prints_a_file_stores_path_for_a_virtual_input_and_nothing_for_other_virtuals(
    root: Path, fac: Fac
) -> None:
    result = fac("--inputs", "count")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [str(root / "build" / "rows.txt")]


@pytest.mark.project("paths")
def test_a_task_has_its_declared_inputs_and_no_outputs(root: Path, fac: Fac) -> None:
    inputs = fac("--inputs", "deploy")
    outputs = fac("--outputs", "deploy")

    assert inputs.status == 0, inputs.err
    assert inputs.out.splitlines() == [str(root / "build" / "a.o"), str(root / "src" / "a.c")]
    assert outputs.status == 0, outputs.err
    assert outputs.out == ""


@pytest.mark.project("paths")
def test_inputs_prints_each_path_once_at_its_first_position_in_target_order(
    root: Path, fac: Fac
) -> None:
    result = fac("--inputs", "deploy", "compile")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        str(root / "build" / "a.o"),
        str(root / "src" / "a.c"),
        str(root / "build" / "gen.h"),
    ]


@pytest.mark.project("paths")
@pytest.mark.parametrize("query", ["--inputs", "--outputs"])
def test_inputs_and_outputs_execute_no_recipe(root: Path, fac: Fac, query: str) -> None:
    result = fac(query, "compile", "deploy")

    assert result.status == 0, result.err
    assert "deployed" not in result.out
    assert not (root / "build" / "a.o").exists()


@pytest.mark.project("paths")
@pytest.mark.parametrize("query", ["--inputs", "--outputs"])
def test_inputs_and_outputs_of_an_unknown_target_fail_as_a_build_does(fac: Fac, query: str) -> None:
    result = fac(query, "compile", "nope")

    assert result.status == 2
    assert result.out == ""
    assert result.err.splitlines()[0] == "fac: error: unknown target 'nope'"


@pytest.mark.project("paths")
@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["--inputs"], "fac: error: --inputs takes the targets whose inputs to print"),
        (["--outputs"], "fac: error: --outputs takes the targets whose outputs to print"),
        (
            ["--outputs", "compile", "--watch"],
            "fac: error: --outputs builds nothing, so it takes no --watch",
        ),
        (
            ["--inputs", "--list", "compile"],
            "fac: error: argument --list: not allowed with argument --inputs",
        ),
    ],
    ids=["inputs-alone", "outputs-alone", "watch", "list"],
)
def test_inputs_and_outputs_fail_without_a_target_or_with_another_mode(
    root: Path, fac: Fac, args: list[str], error: str
) -> None:
    result = fac(*args)

    assert result.status == 2
    assert result.out == ""
    assert result.err.splitlines()[-1] == error
    assert not (root / "build").exists()

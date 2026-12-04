"""Targets: names and output paths on the command line, built in the order given, or the defaults when none is given."""

from pathlib import Path

import pytest

from ..helpers import Fac


@pytest.mark.project("task_args")
def test_arguments_after_double_dash_fill_the_tasks_args_unparsed(fac: Fac) -> None:
    result = fac("echo", "--", "-q", "--out", "x")

    assert result.status == 0, result.err
    assert result.out == "-q --out x\n"


@pytest.mark.project("task_args")
def test_args_parameter_without_double_dash_holds_its_default_else_an_empty_tuple(
    fac: Fac,
) -> None:
    result = fac("greet", "echo")

    assert result.status == 0, result.err
    assert result.out == "hello\n(none)\n"


@pytest.mark.project("task_args")
def test_every_task_taking_args_receives_the_same_arguments(fac: Fac) -> None:
    result = fac("greet", "silent", "echo", "--", "a")

    assert result.status == 0, result.err
    assert result.out == "a\na\n"


@pytest.mark.project("task_args")
def test_arguments_with_a_rule_and_a_task_taking_args_pass(root: Path, fac: Fac) -> None:
    result = fac("note", "echo", "--", "a")

    assert result.status == 0, result.err
    assert result.out == "a\n"
    assert (root / "build" / "note.txt").exists()


@pytest.mark.project("task_args")
def test_arguments_with_only_rules_as_targets_fail(fac: Fac) -> None:
    result = fac("note", "--", "a")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: -- passes arguments to the tasks among the targets, which name none",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("task_args")
def test_arguments_no_task_takes_fail_naming_every_task(fac: Fac) -> None:
    result = fac("silent", "hello", "--", "a")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:19:2: error: task 'silent' takes no arguments, and -- passes some",
        "fac.py:24:2: note: task 'hello' takes none either",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("task_args")
def test_bare_double_dash_before_a_task_taking_no_args_is_ignored(fac: Fac) -> None:
    result = fac("silent", "--")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 1 task.\n"


@pytest.mark.project("task_args")
def test_bare_double_dash_before_a_rule_is_ignored(fac: Fac) -> None:
    result = fac("note", "--")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"


@pytest.mark.project("task_args")
def test_bare_double_dash_empties_the_tasks_args(fac: Fac) -> None:
    result = fac("greet", "--")

    assert result.status == 0, result.err
    assert result.out == "\n"


@pytest.mark.project("task_args")
def test_double_dash_without_targets_exits_two(fac: Fac) -> None:
    result = fac("--", "a")

    assert result.status == 2
    assert result.err.splitlines()[-1] == (
        "fac: error: -- passes arguments to the tasks among the targets, which name none"
    )


@pytest.mark.project("pages")
def test_no_targets_build_the_defaults(root: Path, fac: Fac) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 3 rules.\n"
    assert (root / "build" / "index.html").read_text() == "build/a.html build/b.html"


@pytest.mark.project("pages")
def test_name_shared_by_each_builds_every_rule_of_the_function(root: Path, fac: Fac) -> None:
    result = fac("page")

    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert sorted(path.name for path in (root / "build").glob("*.html")) == ["a.html", "b.html"]


@pytest.mark.project("definition_order")
def test_rule_executes_after_the_rule_outputting_its_input_whatever_the_definition_order(
    root: Path, fac: Fac
) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert (root / "build" / "wrap.txt").read_text() == "[a]"


@pytest.mark.project("directory_holding_outputs")
def test_rule_inputting_a_directory_executes_after_the_rules_outputting_inside_it(
    root: Path, fac: Fac
) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert (root / "build" / "listing.txt").read_text() == "gen.c"


@pytest.mark.project("pages")
def test_path_builds_only_the_rule_outputting_it(root: Path, fac: Fac) -> None:
    result = fac("build/b.html")

    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert sorted(path.name for path in (root / "build").glob("*.html")) == ["b.html"]


@pytest.mark.project("pages")
def test_path_with_backslashes_names_the_same_output(fac: Fac) -> None:
    result = fac("build\\b.html")

    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"


@pytest.mark.project("pages")
def test_function_name_loses_one_trailing_underscore_and_name_replaces_it(fac: Fac) -> None:
    result = fac("list")

    assert result.status == 0, result.err
    assert result.out == "build/a.html build/b.html\n"


@pytest.mark.project("pages")
def test_targets_build_in_the_order_given(root: Path, fac: Fac) -> None:
    fac()

    rebuilt = fac("clean", "index")
    cleaned = fac("index", "clean")

    assert rebuilt.err == "Finished in <elapsed>. Executed 1 task and 3 rules.\n"
    assert cleaned.err == "Finished in <elapsed>. Executed 1 task. 3 outputs up to date.\n"
    assert not (root / "build").exists()


@pytest.mark.project("pages")
def test_unknown_target_fails_listing_the_names(root: Path, fac: Fac) -> None:
    result = fac("pages", "build/c.html")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: unknown target 'pages', 'build/c.html'",
        "fac: note: names: clean, index, list, page",
        "Failed after <elapsed>.",
    ]
    assert not (root / "build" / "index.html").exists()


@pytest.mark.project("tasks_only")
def test_tasks_stay_unexecuted_when_no_targets_and_no_defaults_leave_no_rule(fac: Fac) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.out == ""
    assert result.err == "Finished in <elapsed>. No work to do.\n"


def test_an_empty_fac_py_does_nothing_successfully(root: Path, fac: Fac) -> None:
    (root / "fac.py").write_text("")

    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. No work to do.\n"
    assert sorted(path.name for path in root.iterdir()) == ["fac.py"]


@pytest.mark.project("no_default")
def test_no_targets_and_no_defaults_build_every_rule_and_no_task(root: Path, fac: Fac) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert result.out == ""
    assert (root / "build" / "a.txt").exists()
    assert (root / "build" / "b.txt").exists()


@pytest.mark.project("default_task")
def test_default_task_executes_without_targets(fac: Fac) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.out == "hello\n"


def _list_files(directory: Path) -> list[str]:
    """Return the files under `directory` but Facere's state, relative to it with /."""
    return sorted(
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*")
        if path.is_file() and ".fac" not in path.relative_to(directory).parts
    )


@pytest.mark.project("scopes")
def test_no_targets_build_the_root_scopes_defaults_only(root: Path, fac: Fac) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.out == ""
    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert _list_files(root / "build") == ["release/app.txt"]


@pytest.mark.project("nested_defaults")
def test_no_targets_and_no_root_default_build_every_rule_the_subdirectories_included(
    root: Path, fac: Fac
) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.out == ""
    assert _list_files(root / "build") == ["lib/a.txt", "lib/b.txt", "top.txt"]


@pytest.mark.project("scopes")
def test_a_directory_scope_builds_its_defaults(root: Path, fac: Fac) -> None:
    result = fac("lib")

    assert result.status == 0, result.err
    assert result.out == ""
    assert _list_files(root / "build") == ["lib/a.txt"]


@pytest.mark.project("scopes")
def test_a_scope_without_defaults_builds_every_rule_in_it_nested_scopes_included_and_no_task(
    root: Path, fac: Fac
) -> None:
    result = fac("tools")

    assert result.status == 0, result.err
    assert result.out == ""
    assert _list_files(root / "build") == [
        "tools/debug/cc.txt",
        "tools/gen.txt",
        "tools/release/cc.txt",
    ]


@pytest.mark.project("scopes")
def test_a_value_scope_builds_every_rule_in_it(root: Path, fac: Fac) -> None:
    result = fac("debug")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["debug/app.txt"]


@pytest.mark.project("scopes")
def test_a_star_part_matches_one_part_of_each_name(root: Path, fac: Fac) -> None:
    result = fac("*.release")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["tools/release/cc.txt"]


@pytest.mark.project("scopes")
def test_a_trailing_star_builds_everything_named_in_the_scope_tasks_included(
    root: Path, fac: Fac
) -> None:
    result = fac("lib.*")

    assert result.status == 0, result.err
    assert result.out == "lib.test\n"
    assert _list_files(root / "build") == ["lib/a.txt", "lib/b.txt"]


@pytest.mark.project("scopes")
def test_a_pattern_matching_nothing_is_an_unknown_target(root: Path, fac: Fac) -> None:
    result = fac("*.nope", "lib")

    assert result.status == 2
    assert result.err.splitlines()[0] == "fac: error: unknown target '*.nope'"
    assert not (root / "build").exists()


@pytest.mark.project("scopes")
def test_a_scopes_defaults_execute_in_order_each_task_ending_a_batch(fac: Fac) -> None:
    result = fac("ops")

    assert result.status == 0, result.err
    assert result.out == "first: False\nsecond: True\n"


@pytest.mark.project("scopes")
def test_a_fac_py_path_and_double_colon_name_a_definition_in_a_directory_giving_no_name(
    root: Path, fac: Fac
) -> None:
    result = fac("my.lib/fac.py::x")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["my-lib/x.txt"]


@pytest.mark.project("scopes")
def test_double_colon_names_a_value_scope_in_a_directory_giving_no_name(
    root: Path, fac: Fac
) -> None:
    result = fac("my.lib/fac.py::release")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["my-lib/release/y.txt"]


@pytest.mark.project("scopes")
def test_a_star_part_never_matches_a_directory_giving_no_name(fac: Fac) -> None:
    result = fac("*.x")

    assert result.status == 2
    assert result.err.splitlines()[0] == "fac: error: unknown target '*.x'"


@pytest.mark.project("scopes")
def test_double_colon_resolves_the_name_in_the_fac_pys_directory_scope(
    root: Path, fac: Fac
) -> None:
    result = fac("lib/fac.py::b", "fac.py::debug.app")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["debug/app.txt", "lib/b.txt"]


@pytest.mark.project("scopes")
def test_double_colon_after_a_path_no_fac_py_holds_is_an_unknown_target(fac: Fac) -> None:
    result = fac("nope/fac.py::x")

    assert result.status == 2
    assert result.err.splitlines()[0] == "fac: error: unknown target 'nope/fac.py::x'"


@pytest.mark.project("scopes")
def test_a_directory_path_builds_every_rule_with_an_output_inside_it(root: Path, fac: Fac) -> None:
    result = fac("build/release/")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["release/app.txt"]


@pytest.mark.project("directories")
def test_a_directory_path_builds_the_rules_writing_to_a_file_store_inside_it(
    root: Path, fac: Fac
) -> None:
    result = fac("build/data/")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert _list_files(root / "build") == ["data/gen/x.c", "data/rows.txt"]


@pytest.mark.project("directories")
def test_the_output_directory_builds_every_rule_outputting_inside_it_and_no_task(
    root: Path, fac: Fac
) -> None:
    result = fac("build/")

    assert result.status == 0, result.err
    assert result.out == ""
    assert _list_files(root / "build") == ["data/gen/x.c", "data/rows.txt", "stamp.txt"]
    assert not (root / "site").exists()


@pytest.mark.project("directories")
def test_a_path_inside_a_directory_output_builds_the_rule_outputting_that_directory(
    root: Path, fac: Fac
) -> None:
    result = fac("build/data/gen/x.c")

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["data/gen/x.c"]


@pytest.mark.project("directories")
@pytest.mark.parametrize("target", ["build/data/gen/", "build/data/gen/sub/"])
def test_a_directory_path_that_is_or_lies_in_a_directory_output_builds_its_rule(
    root: Path, fac: Fac, target: str
) -> None:
    result = fac(target)

    assert result.status == 0, result.err
    assert _list_files(root / "build") == ["data/gen/x.c"]


@pytest.mark.project("directories")
def test_a_directory_path_with_no_output_inside_it_is_an_unknown_target(
    root: Path, fac: Fac
) -> None:
    result = fac("build/none/")

    assert result.status == 2
    assert result.err.splitlines()[0] == "fac: error: unknown target 'build/none/'"
    assert not (root / "build").exists()


@pytest.mark.project("directories")
def test_a_name_that_is_a_directory_holding_outputs_suggests_the_directory_before_it_exists(
    root: Path, fac: Fac
) -> None:
    result = fac("site")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: unknown target 'site'",
        "fac: note: site is a directory: write site/ to build what lies in it",
        "fac: note: names: check, generate, page, row, stamp",
        "Failed after <elapsed>.",
    ]
    assert not (root / "site").exists()


@pytest.mark.project("keyed")
def test_double_colon_name_with_a_key_builds_the_rule_writing_that_virtual_output(
    root: Path, fac: Fac
) -> None:
    result = fac("lib/fac.py::note[about]")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert (root / "notes.json").read_text() == '{"about": "about"}'


@pytest.mark.project("keyed")
def test_double_colon_name_with_a_key_no_virtual_output_has_is_an_unknown_target(
    fac: Fac,
) -> None:
    result = fac("lib/fac.py::note[nope]")

    assert result.status == 2
    assert result.err.splitlines()[0] == "fac: error: unknown target 'lib/fac.py::note[nope]'"


@pytest.mark.project("pages")
def test_an_argument_setting_a_variable_fails_pointing_at_task_arguments(
    root: Path, fac: Fac
) -> None:
    result = fac("list", "PORT=/dev/ttyUSB2")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: 'PORT=/dev/ttyUSB2' sets a variable, though Facere takes none: write task arguments after --, as in fac list -- PORT=/dev/ttyUSB2",
        "Failed after <elapsed>.",
    ]
    assert not (root / "build").exists()


@pytest.mark.project("pages")
def test_a_target_holding_a_character_no_name_holds_fails_naming_it(fac: Fac) -> None:
    result = fac("a@b", "te*", "index")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: target 'a@b' holds '@', though a name holds only letters, digits, _, -, ., and * as a whole part",
        "fac: error: target 'te*' holds '*', though a name holds only letters, digits, _, -, ., and * as a whole part",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("paths")
def test_a_name_that_is_an_outputs_path_suggests_the_path(root: Path, fac: Fac) -> None:
    result = fac("stamp.txt")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: unknown target 'stamp.txt'",
        "fac: note: stamp.txt is a file: write ./stamp.txt to build it",
        "fac: note: names: generate, stamp",
        "Failed after <elapsed>.",
    ]
    assert not (root / "stamp.txt").exists()


@pytest.mark.project("paths")
def test_a_name_that_is_an_output_directory_suggests_the_directory(fac: Fac) -> None:
    fac("generate")

    result = fac("gen")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: unknown target 'gen'",
        "fac: note: gen is a directory: write gen/ to build what lies in it",
        "fac: note: names: generate, stamp",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("paths")
def test_a_name_that_no_path_answers_to_suggests_no_path(fac: Fac) -> None:
    result = fac("other")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: unknown target 'other'",
        "fac: note: names: generate, stamp",
        "Failed after <elapsed>.",
    ]

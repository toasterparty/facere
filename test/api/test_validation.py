"""Collection errors: each fails before any recipe executes, in GNU format, naming every definition involved and how to fix it."""

import sys
from pathlib import Path, PurePosixPath

import pytest

from ..helpers import Fac


@pytest.mark.project("case_clash")
def test_two_rules_outputting_one_path_compared_without_case_fail(root: Path, fac: Fac) -> None:
    result = fac("lower")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: 2 outputs claim build/x.txt, compared without case",
        "fac.py:4:2: note: rule 'lower' (build/x.txt) outputs build/x.txt",
        "fac.py:9:2: note: rule 'upper' (build/X.txt) outputs build/X.txt",
        "Failed after <elapsed>.",
    ]
    assert not (root / "build" / "x.txt").exists()


@pytest.mark.project("dir_output_conflict")
def test_an_output_inside_another_rules_directory_output_fails_unlike_one_inside_its_own(
    root: Path, fac: Fac
) -> None:
    result = fac("bundle")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:21:2: error: rule 'icon' (build/assets/img/icon.txt) outputs build/assets/img/icon.txt, which lies in build/assets, which rule 'assets' (build/assets) outputs, and a directory output owns everything in it",
        "fac.py:16:2: note: rule 'assets' (build/assets) outputs build/assets",
        "fac.py:11:2: error: rule 'extra' (build/gen/extra.c) outputs build/gen/extra.c, which lies in build/gen, which rule 'generate' (build/gen) outputs, and a directory output owns everything in it",
        "fac.py:6:2: note: rule 'generate' (build/gen) outputs build/gen",
        "Failed after <elapsed>.",
    ]
    assert not (root / "build").exists()


@pytest.mark.project("args_misuse")
def test_args_parameter_outside_one_task_or_filled_by_a_keyword_fails(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: rule rule_args takes words, annotated fac.Args, but only a task receives the command line's arguments",
        "fac.py:9:2: error: task two_args takes 2 parameters annotated fac.Args, though only one receives the arguments after --",
        "fac.py:14:2: error: parameter words is annotated fac.Args, so only the command line fills it",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("declared_in_shared_module")
def test_error_in_a_definition_a_module_declared_notes_the_decorator(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:1:1: error: starred takes *paths, which no rule or task can fill",
        "tools/tasks.py:4:2: note: declared here",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("rule_without_output")
def test_rule_without_output_fails(fac: Fac) -> None:
    result = fac("nothing")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: rule nothing declares no output",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("task_with_output")
def test_task_with_output_fails(fac: Fac) -> None:
    result = fac("report")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: task report declares an output, but a task writes no tracked output",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("star_parameters")
def test_rule_taking_star_args_or_star_star_kwargs_fails(fac: Fac) -> None:
    result = fac("positional")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: positional takes *paths, which no rule or task can fill",
        "fac.py:9:2: error: keyword takes **options, which no rule or task can fill",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("not_a_path")
def test_path_parameter_holding_no_path_fails_naming_its_annotation(fac: Fac) -> None:
    result = fac("copy")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: parameter source is annotated fac.Input but holds '', not a path",
        "fac.py:9:2: error: parameter pages is annotated list[fac.Input] but holds 'a.md', not a list of paths",
        "fac.py:14:2: error: parameter out is annotated fac.Output but holds '', not a path",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("empty_name")
def test_empty_name_fails(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: the name '' is empty, though a name part holds one or more letters, digits, _, or -",
        "fac.py:9:2: error: the name '' is empty, though a name part holds one or more letters, digits, _, or -",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("invalid_name")
def test_name_holding_anything_but_letters_digits_underscores_and_dashes_fails(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: the name 'a.b' holds '.', though a name part holds only letters, digits, _, and -",
        "fac.py:9:2: error: the name 'x y' holds ' ', though a name part holds only letters, digits, _, and -",
        "fac.py:14:2: error: name= takes a string, not 3",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unreadable_annotation")
def test_annotation_facere_cannot_read_fails(fac: Fac) -> None:
    result = fac("optional")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:6:2: error: parameter source has an annotation Facere can't read, and reads only fac.Input, fac.OrderOnly, fac.Output, fac.Input[fac.Virtual], and fac.Output[fac.Virtual], each alone or in a list, and fac.Args",
        "fac.py:11:2: error: can't read the annotations of undefined: NameError: name 'Missing' is not defined",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("state_output")
def test_output_holding_the_state_fails(fac: Fac) -> None:
    result = fac("everything")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: rule 'everything' (build) outputs build, which holds Facere's state",
        "fac.py:9:2: error: rule 'inside' (build/.fac/a) outputs build/.fac/a, which holds Facere's state",
        "fac.py:9:2: error: rule 'inside' (build/.fac/a) outputs build/.fac/a, which lies in build, which rule 'everything' (build) outputs, and a directory output owns everything in it",
        "fac.py:4:2: note: rule 'everything' (build) outputs build",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("out_dir_input")
def test_rule_input_holding_the_output_directory_fails(fac: Fac) -> None:
    result = fac("tree")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: rule 'tree' (build/tree.tar) inputs ., which holds the output directory build, so its content changes on every build",
        "fac.py:9:2: error: rule 'build_dir' (build/build.tar) inputs build, which holds the output directory build, so its content changes on every build",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("out_dir_input")
def test_root_input_passes_once_the_output_directory_lies_outside_the_root(fac: Fac) -> None:
    result = fac("--out", "../elsewhere", "tree")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:9:2: error: rule 'build_dir' (../elsewhere/build.tar) inputs ../elsewhere, which holds the output directory ../elsewhere, so its content changes on every build",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("out_dir_input")
def test_root_input_passes_with_the_output_directory_the_roots_parent(root: Path, fac: Fac) -> None:
    project = root / "project"
    project.mkdir()
    (root / "fac.py").rename(project / "fac.py")

    result = fac("--out", "..", "tree", cwd=project)

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:9:2: error: rule 'build_dir' (../build.tar) inputs .., which holds the output directory .., so its content changes on every build",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("shared_function_name")
def test_two_functions_sharing_a_name_fail(fac: Fac) -> None:
    result = fac("docs")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: 2 definitions share the name docs",
        "fac.py:4:2: note: rule 'docs' (build/a) is defined here",
        "fac.py:9:2: note: rule 'docs' (build/b) is defined here",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("shared_task_name")
def test_two_tasks_sharing_a_name_fail(fac: Fac) -> None:
    result = fac("greet")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:8:1: error: 2 definitions share the name greet",
        "fac.py:8:1: note: task 'greet' is defined here",
        "fac.py:9:1: note: task 'greet' is defined here",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("no_value")
def test_parameter_without_value_fails(fac: Fac) -> None:
    result = fac("copy")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: parameter source has no value",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("option_name")
def test_parameter_named_after_an_option_fails(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: parameter always is named after a fac.rule option, so no keyword argument can fill it",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unhashable")
def test_value_facere_cannot_hash_fails_naming_its_type(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:8:2: error: function page reads global LOCK, of type _thread.lock, which Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "fac.py:8:2: error: rule 'page' (build/a) reads parameter lock, of type _thread.lock, which Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("self_holding")
def test_value_holding_itself_fails_collection(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:7:2: error: function page reads global LOOP, of type list, which Facere can't hash, since it holds itself",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("os_environ")
def test_os_environ_value_fails_collection_naming_the_variable(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:8:2: error: function page reads global ENV, of type os._Environ, which Facere can't hash, since it is the inherited environment, which stays out of fingerprints",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("out_of_band_buffer")
def test_value_reducing_to_an_out_of_band_buffer_from_protocol_5_hashes(fac: Fac) -> None:
    assert fac("page").status == 0


@pytest.mark.project("pure_path")
def test_pathlib_path_value_fails_naming_string_paths(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        # Python 3.13 alone defines the class in pathlib._local.
        f"fac.py:6:2: error: rule 'page' (build/a) reads parameter directory, of type {PurePosixPath.__module__}.PurePosixPath, which Facere can't hash, since Facere paths are strings with /",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unreadable_source")
def test_rule_whose_source_facere_cannot_read_fails(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.startswith(
        "fac.py:4:1: error: function page has no source Facere can read, which a rule's fingerprint needs: "
    )


@pytest.mark.project("unreadable_lambda")
def test_rule_reading_a_lambda_whose_source_facere_cannot_read_fails(root: Path, fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        f"fac.py:11:2: error: function page reads a lambda, whose module has no source Facere can read, which a rule's fingerprint needs: [Errno 2] No such file or directory: {str(root / 'gone.py')!r}",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unannotated_file")
def test_unannotated_value_naming_a_file_under_the_root_fails(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: rule 'page' (build/a) reads parameter source, which names the path notes.txt unannotated",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unannotated_output")
def test_unannotated_value_naming_a_path_a_rule_outputs_fails(fac: Fac) -> None:
    result = fac("index")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:9:2: error: rule 'index' (build/index.html) reads parameter pages, which names the path build/page.html unannotated",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("global_path")
def test_global_naming_a_file_under_the_root_fails(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:6:2: error: function page reads global NOTES, which names the path notes.txt",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("task_path_value")
def test_task_value_naming_a_file_under_the_root_passes(fac: Fac) -> None:
    result = fac("show")

    assert result.status == 0, result.err
    assert result.out == "notes.txt notes.txt\n"


@pytest.mark.project("scratch_path")
def test_unannotated_value_naming_a_scratch_file_in_the_output_directory_passes(fac: Fac) -> None:
    fac()

    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. No work to do. 1 output up to date.\n"


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows separates paths with \\")
@pytest.mark.project("backslash_input")
def test_input_written_with_backslashes_matches_the_rule_outputting_it(
    root: Path, fac: Fac
) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert (root / "build" / "b.txt").read_text() == "a"


@pytest.mark.project("outside_path")
def test_unannotated_value_naming_a_file_outside_the_root_passes(root: Path, fac: Fac) -> None:
    result = fac("page", cwd=root / "root")

    assert result.status == 0, result.err
    assert (root / "root" / "build" / "page.txt").read_text() == "../notes.txt"


@pytest.mark.project("str_list")
def test_value_annotated_str_may_name_a_file(root: Path, fac: Fac) -> None:
    result = fac("page")

    assert result.status == 0
    assert (root / "build" / "page.txt").read_text() == "notes.txt"


@pytest.mark.project("str_value")
def test_value_annotated_str_skips_the_path_check(root: Path, fac: Fac) -> None:
    result = fac("page")

    assert result.status == 0
    assert (root / "build" / "page.txt").read_text() == "notes.txt"


@pytest.mark.project("missing_source")
def test_missing_source_fails(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: rule 'page' (build/page.html) inputs page.md, which doesn't exist, and no rule outputs it",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("cycle")
def test_dependency_cycle_fails_printing_the_full_loop(fac: Fac) -> None:
    result = fac("first")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: dependency cycle: rule 'first' (build/a) -> rule 'third' (build/c) -> rule 'second' (build/b) -> rule 'first' (build/a)",
        "fac.py:4:2: note: rule 'first' (build/a) inputs build/c, which rule 'third' (build/c) outputs",
        "fac.py:14:2: note: rule 'third' (build/c) inputs build/b, which rule 'second' (build/b) outputs",
        "fac.py:9:2: note: rule 'second' (build/b) inputs build/a, which rule 'first' (build/a) outputs",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("cycle_from_outside")
def test_dependency_cycle_reached_from_outside_names_only_its_members(fac: Fac) -> None:
    result = fac("entry")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:9:2: error: dependency cycle: rule 'first' (build/a) -> rule 'second' (build/b) -> rule 'first' (build/a)",
        "fac.py:9:2: note: rule 'first' (build/a) inputs build/b, which rule 'second' (build/b) outputs",
        "fac.py:14:2: note: rule 'second' (build/b) inputs build/a, which rule 'first' (build/a) outputs",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("directory_holding_own_output")
def test_rule_inputting_a_directory_holding_its_own_output_fails_as_a_cycle(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: dependency cycle: rule 'generate' (src/gen.c) -> rule 'generate' (src/gen.c)",
        "fac.py:4:2: note: rule 'generate' (src/gen.c) inputs src, which holds src/gen.c, which rule 'generate' (src/gen.c) outputs",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("each_not_dict")
def test_each_item_that_is_not_a_dict_fails(fac: Fac) -> None:
    result = fac("touch")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: each= item 1 is a list, not a dict",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("each_unknown_key")
def test_each_item_key_naming_no_parameter_fails(fac: Fac) -> None:
    result = fac("touch")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: each= item 0 fills 'ouput', which names no parameter",
        "fac.py:4:2: error: parameter output has no value",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("load_error")
def test_error_in_fac_py_prints_its_traceback_then_its_location(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == "fac.py:1:19: error: loading fac.py raised NameError"
    assert "NameError: name 'UNDEFINED' is not defined" in result.err


@pytest.mark.project("always_task")
def test_task_marked_always_fails_since_every_task_executes_whenever_asked(fac: Fac) -> None:
    result = fac("check")

    assert result.status == 2
    assert result.err.startswith("fac.py:4:2: error: fac.task takes no always= option")

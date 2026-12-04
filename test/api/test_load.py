"""Loading every fac.py under the root into one graph: the walk that finds them, fac.exclude, fac.here, names dotted by directory, per-file settings, and load errors."""

import sys
from pathlib import Path

import pytest

from ..helpers import Fac

_TRAP = 'raise RuntimeError("a skipped fac.py loaded")\n'


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.project("two_files")
def test_every_fac_py_below_the_root_joins_one_graph(root: Path, fac: Fac) -> None:
    result = fac()

    assert result == (0, "", "Finished in <elapsed>. Executed 2 rules.\n")
    assert (root / "build" / "page.txt").read_text() == "page\n"
    assert (root / "build" / "lib" / "a.o").read_text() == "INT A;\n"


@pytest.mark.project("two_files")
def test_a_name_below_the_root_is_dotted_by_its_directory(root: Path, fac: Fac) -> None:
    assert fac("lib.test").out == "lib tests\n"
    assert fac("test").out == "root tests\n"

    assert fac("lib.obj").status == 0
    assert (root / "build" / "lib" / "a.o").exists()
    assert not (root / "build" / "page.txt").exists()


@pytest.mark.project("two_files")
def test_fac_here_gives_a_path_in_the_fac_py_directory_relative_to_the_root(
    root: Path, fac: Fac
) -> None:
    (root / "lib" / "a.c").unlink()

    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "lib/fac.py:4:2: error: rule 'lib.obj' (build/lib/a.o) inputs lib/a.c, which doesn't exist, and no rule outputs it",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("here_in_module")
def test_fac_here_in_a_shared_module_fails_loading_naming_the_modules_line(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == "fac.py:3:10: error: loading fac.py raised RuntimeError"
    assert 'tools/build.py", line 5, in locate' in result.err.replace("\\", "/")
    assert "RuntimeError: fac.here works only in a fac.py while it loads" in result.err


def test_fac_here_given_an_empty_path_fails_loading(root: Path, fac: Fac) -> None:
    _write(root / "fac.py", 'import facere as fac\n\nfac.here("")\n')

    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == "fac.py:3:1: error: loading fac.py raised ValueError"
    assert "ValueError: a path is empty" in result.err


@pytest.mark.project("here_in_recipe")
def test_fac_here_in_a_recipe_fails_the_rule(fac: Fac) -> None:
    result = fac()

    assert result.status == 1
    assert "RuntimeError: fac.here works only in a fac.py while it loads" in result.err
    assert result.err.splitlines()[-2] == "fac.py:4:2: error: rule 'locate' (build/a.txt) failed"


@pytest.mark.project("skipped_dirs")
def test_the_walk_skips_hidden_directories_the_output_directory_and_other_output_directories(
    root: Path, fac: Fac
) -> None:
    _write(root / ".hidden" / "fac.py", _TRAP)
    _write(root / "build" / "fac.py", _TRAP)
    _write(root / "other-out" / "fac.py", _TRAP)
    _write(root / "other-out" / ".fac" / "state.db", "")

    result = fac("check")

    assert result == (0, "ok\n", "Finished in <elapsed>. Executed 1 task.\n")


@pytest.mark.skipif(sys.platform == "win32", reason="a symlink needs a privilege on Windows")
@pytest.mark.project("skipped_dirs")
def test_the_walk_never_enters_a_linked_directory(
    root: Path, fac: Fac, tmp_path_factory: pytest.TempPathFactory
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    _write(elsewhere / "fac.py", _TRAP)
    (root / "linked").symlink_to(elsewhere, target_is_directory=True)

    result = fac("check")

    assert result == (0, "ok\n", "Finished in <elapsed>. Executed 1 task.\n")


@pytest.mark.project("exclude")
def test_an_excluded_directory_loads_no_fac_py_though_fac_sources_lists_its_files(
    root: Path, fac: Fac
) -> None:
    result = fac()

    assert result == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")
    assert (root / "build" / "listing.txt").read_text() == "vendor/a.c"


@pytest.mark.project("exclude_below_root")
def test_fac_exclude_below_the_root_fails_loading(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == (
        "lib/fac.py:3:1: error: loading lib/fac.py raised RuntimeError"
    )
    assert "RuntimeError: fac.exclude works only in the root's fac.py" in result.err


@pytest.mark.project("exclude_invalid")
def test_fac_exclude_given_reserved_pattern_syntax_fails_loading(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == "fac.py:3:1: error: loading fac.py raised ValueError"
    assert "ValueError: fac.exclude got 'a?'" in result.err


@pytest.mark.project("load_errors")
def test_every_fac_py_that_fails_to_load_prints_its_error(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert "ValueError: lib fails" in result.err
    lines = result.err.splitlines()
    assert lines[-3] == "lib/fac.py:1:1: error: loading lib/fac.py raised ValueError"
    assert lines[-2].startswith("web/fac.py:3:1: error: this project needs Facere 99 or newer")
    assert lines[-1] == "Failed after <elapsed>."


@pytest.mark.project("name_clash")
def test_a_definition_named_as_a_directory_scope_fails_naming_both(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: rule 'lib' (build/lib.txt) is named as a scope",
        "lib/fac.py:1:1: note: lib/fac.py lies in the scope lib",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unnamed_dir")
def test_a_fac_py_in_a_directory_giving_no_name_part_is_built_by_default_and_named_by_its_file(
    root: Path, fac: Fac
) -> None:
    result = fac()

    assert result.status == 1
    assert result.err.splitlines()[-2:] == [
        "my.lib/fac.py:4:2: error: rule 'my.lib/fac.py::x' (build/x.txt) failed",
        "Failed after <elapsed>. Executed 1 rule.",
    ]
    assert (root / "build" / "page.txt").exists()


@pytest.mark.project("settings")
def test_fac_console_sets_the_default_for_the_rules_its_own_file_defines(fac: Fac) -> None:
    result = fac()

    assert result == (0, "loud\n", "Finished in <elapsed>. Executed 2 rules.\n")


@pytest.mark.project("epoch_below_root")
def test_fac_epoch_below_the_root_fails_loading(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == (
        "lib/fac.py:3:1: error: loading lib/fac.py raised RuntimeError"
    )
    assert "RuntimeError: fac.epoch works only in the root's fac.py" in result.err


@pytest.mark.project("env_conflict")
def test_fac_env_conflicting_across_files_fails_naming_both_lines(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "lib/fac.py:3:1: error: fac.env sets LC_ALL to 'POSIX', though another call set it to 'C'",
        "fac.py:3:1: note: fac.env sets LC_ALL here",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("declare_in_recipe")
def test_a_definition_made_after_loading_fails_since_it_joins_no_graph(fac: Fac) -> None:
    result = fac("declare")

    assert result.status == 1
    assert "RuntimeError: @fac.task works only while a fac.py loads" in result.err


@pytest.mark.project("reload")
def test_a_target_after_a_task_builds_from_the_fac_py_below_the_root_as_the_task_left_it(
    root: Path, fac: Fac
) -> None:
    result = fac("write_sub", "sub.x")

    assert result.status == 0, result.err
    assert (root / "build" / "x.txt").read_text() == "new"

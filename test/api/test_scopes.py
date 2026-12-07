"""Scopes as values: fac.scope and fac.Scope, scope.out and scope.scope placing outputs, and each= on tasks."""

import copy
from pathlib import Path

import pytest

import facere as fac

from ..helpers import Fac, edit


def test_a_scope_is_a_value_equal_by_its_name_directory_and_defaults() -> None:
    release = fac.scope("server").scope("release")

    assert release == fac.scope("server").scope("release")
    assert hash(release) == hash(fac.scope("server").scope("release"))
    assert release != fac.scope("server", default=True).scope("release")
    assert release != fac.scope("server").scope("release", out="rel")
    assert release.parts == ("server", "release")
    assert release.out_dir == "server/release"
    assert not release.is_default
    assert repr(release) == "fac.scope('server.release')"


def test_a_scope_is_immutable_and_copies_as_an_equal_value() -> None:
    release = fac.scope("server").scope("release")

    with pytest.raises(AttributeError):
        release.out_dir = "elsewhere"
    with pytest.raises(AttributeError):
        del release.parts
    assert copy.deepcopy(release) == release
    assert release.out_dir == "server/release"


def test_a_scopes_directory_nests_under_the_outer_ones_and_out_none_keeps_it() -> None:
    assert fac.scope("release").out_dir == "release"
    assert fac.scope("release", out=None).out_dir is None
    assert fac.scope("server", out=None).scope("release").out_dir == "release"
    assert fac.scope("server").scope("release", out=None).out_dir == "server"
    assert fac.scope("server").scope("fast", out="a/./rel/").out_dir == "server/a/rel"
    assert fac.scope("release", out=".").out_dir is None


@pytest.mark.parametrize("name", ["a.b", "a b", "*", "", 7])
def test_fac_scope_given_a_name_that_is_no_name_part_raises(name: object) -> None:
    with pytest.raises(ValueError, match="fac.scope takes a name"):
        fac.scope(name)  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize("out", ["", "../x", "a/../b", "/abs"])
def test_fac_scope_given_an_out_outside_the_output_directory_raises(out: str) -> None:
    with pytest.raises(ValueError, match="fac.scope takes out="):
        fac.scope("release", out=out)


@pytest.mark.project("configurations")
def test_each_row_carries_its_scope_into_its_name_and_its_output_directory(
    root: Path, fac: Fac
) -> None:
    assert fac("release.cc") == (0, "", "Finished in <elapsed>. Executed 2 rules.\n")

    assert (root / "build" / "release" / "src" / "a.o").read_text() == (
        "fac.scope('release') int a;\n"
    )
    assert (root / "build" / "release" / "src" / "b.o").read_text() == (
        "fac.scope('release') int b;\n"
    )
    assert not (root / "build" / "debug").exists()

    assert fac() == (0, "", "Finished in <elapsed>. Executed 2 rules. 2 outputs up to date.\n")
    assert (root / "build" / "debug" / "src" / "a.o").read_text() == "fac.scope('debug') int a;\n"


@pytest.mark.project("nested")
def test_a_nested_scope_places_outputs_inside_the_outer_scopes_directory(
    root: Path, fac: Fac
) -> None:
    assert fac("server.release.write").status == 0
    assert (root / "build" / "server" / "release" / "a.txt").read_text() == (
        "fac.scope('server.release')"
    )
    assert not (root / "build" / "release").exists()

    assert fac().status == 0
    assert (root / "build" / "release" / "a.txt").read_text() == "fac.scope('client.release')"
    assert (root / "build" / "server" / "rel" / "a.txt").read_text() == "fac.scope('server.fast')"
    assert (root / "build" / "server" / "release" / "kept.txt").read_text() == "kept"


@pytest.mark.project("out_errors")
def test_scope_out_given_a_path_elsewhere_in_the_output_directory_fails_naming_both(
    fac: Fac,
) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines()[-2] == "fac.py:4:9: error: loading fac.py raised ValueError"
    assert (
        "ValueError: scope 'server.release' places paths in build/server/release, and build/other/x lies in the output directory outside it: pass that path directly"
        in result.err
    )


@pytest.mark.project("none_scope")
def test_a_row_holding_none_leaves_its_rule_in_the_directory_scope(root: Path, fac: Fac) -> None:
    assert fac("cc") == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")
    assert (root / "build" / "a.o").read_text() == "None"

    assert fac("release.cc") == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")
    assert (root / "build" / "release" / "a.o").read_text() == "fac.scope('release')"


@pytest.mark.project("bad_scope")
def test_a_scope_parameter_holding_no_scope_or_two_scope_parameters_fail(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: parameter scope is annotated fac.Scope but holds 'release', not a fac.Scope or None",
        "fac.py:9:2: error: link takes 2 parameters annotated fac.Scope, though a rule or task has one scope",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("service_tasks")
def test_each_row_of_a_task_defines_a_task_in_its_rows_scope(fac: Fac) -> None:
    assert fac("web.start") == (
        0,
        "start web in fac.scope('web')\n",
        "Finished in <elapsed>. Executed 1 task.\n",
    )
    assert fac("db.start").out == "start db in fac.scope('db')\n"


@pytest.mark.project("unscoped_tasks")
def test_rows_of_a_task_sharing_a_name_fail_noting_a_scope_per_row(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:4:2: error: 2 definitions share the name start",
        "fac.py:4:2: note: give each row its own fac.Scope",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("lib_scopes")
def test_a_scope_made_in_a_shared_module_lies_under_each_fac_pys_directory_scope(
    root: Path, fac: Fac
) -> None:
    assert fac("lib.release.cc") == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")
    assert (root / "build" / "release" / "lib" / "a.o").read_text() == "lib"
    assert not (root / "build" / "release" / "a.o").exists()

    assert fac("release.cc") == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")
    assert (root / "build" / "release" / "a.o").read_text() == "root"


@pytest.mark.project("rename")
def test_renaming_a_scope_that_moves_no_output_executes_nothing(root: Path, fac: Fac) -> None:
    assert fac("alpha.cc") == (0, "", "Finished in <elapsed>. Executed 1 rule.\n")

    edit(root / "fac.py", '"alpha"', '"beta"')

    assert fac("beta.cc") == (0, "", "Finished in <elapsed>. No work to do. 1 output up to date.\n")


@pytest.mark.project("conflicts")
def test_a_name_both_scope_and_rule_and_scopes_disagreeing_on_default_fail(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:9:2: error: fac.Scope values named server disagree on default=",
        "fac.py:9:2: note: rule 'server.release.cc' (build/a.o) holds one given default=False",
        "fac.py:9:2: note: rule 'server.release.cc' (build/b.o) holds one given default=True",
        "fac.py:14:2: error: rule 'server' (build/server.txt) is named as a scope",
        "fac.py:9:2: note: rule 'server.release.cc' (build/a.o) lies in the scope server",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unnamed_conflict")
def test_names_clashing_in_a_directory_giving_no_name_part_fail_as_in_a_named_one(
    fac: Fac,
) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "my.lib/fac.py:9:2: error: rule 'my.lib/fac.py::release' (build/release.txt) is named as a scope",
        "my.lib/fac.py:4:2: note: rule 'my.lib/fac.py::release.cc' (build/a.o) lies in the scope my.lib/fac.py::release",
        "my.lib/fac.py:14:2: error: 2 definitions share the name my.lib/fac.py::test",
        "my.lib/fac.py:14:2: note: give each row its own fac.Scope",
        "Failed after <elapsed>.",
    ]

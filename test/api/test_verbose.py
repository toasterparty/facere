"""-v names why each rule executes, on the line before its commands, from what decided it stale."""

import shlex
import sys
from pathlib import Path

import pytest

from ..helpers import Fac, edit

COMMAND = f"{shlex.quote(sys.executable)} -c pass"


@pytest.mark.project("reasons")
def test_a_rule_never_built_executes_for_its_first_run(fac: Fac) -> None:
    result = fac("-v", "compile")

    assert result.status == 0, result.err
    assert result.err.splitlines() == [
        "fac: rule 'compile' (build/a.o) executes: first-run",
        COMMAND,
        "Finished in <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("reasons")
def test_an_edited_input_is_named(root: Path, fac: Fac) -> None:
    fac("compile")
    (root / "src" / "a.c").write_text("int b;\n")

    result = fac("-v", "compile")

    assert result.err.splitlines()[:2] == [
        "fac: rule 'compile' (build/a.o) executes: inputs src/a.c",
        COMMAND,
    ]


@pytest.mark.project("reasons")
def test_an_edited_input_the_recipe_reported_is_named_as_added(root: Path, fac: Fac) -> None:
    fac("compile")
    (root / "src" / "a.h").write_text("int i;\n")

    result = fac("-v", "compile")

    assert result.err.splitlines()[:2] == [
        "fac: rule 'compile' (build/a.o) executes: added-inputs src/a.h",
        COMMAND,
    ]


@pytest.mark.project("reasons")
def test_an_edited_output_is_named(root: Path, fac: Fac) -> None:
    fac("compile")
    (root / "build" / "a.o").write_text("tampered")

    result = fac("-v", "compile")

    assert result.err.splitlines()[:2] == [
        "fac: rule 'compile' (build/a.o) executes: outputs build/a.o",
        COMMAND,
    ]


@pytest.mark.project("reasons")
def test_an_edited_recipe_is_code(root: Path, fac: Fac) -> None:
    fac("compile")
    edit(root / "fac.py", "fac.read_text(source))", "fac.read_text(source) + '\\n')")

    result = fac("-v", "compile")

    assert result.err.splitlines()[:2] == [
        "fac: rule 'compile' (build/a.o) executes: code",
        COMMAND,
    ]


@pytest.mark.project("reasons")
def test_a_rule_marked_always_executes_for_that_reason_on_every_invocation(fac: Fac) -> None:
    fac("stamp")

    result = fac("-v", "stamp")

    assert result.err.splitlines() == [
        "fac: rule 'stamp' (build/stamp.txt) executes: always",
        "Finished in <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("reasons")
def test_a_new_file_that_dropped_the_rules_record_is_named(root: Path, fac: Fac) -> None:
    fac("compile")
    (root / "include").mkdir()
    (root / "include" / "a.h").write_text("int shadow;\n")

    result = fac("-v", "compile")

    assert result.err.splitlines()[:2] == [
        "fac: rule 'compile' (build/a.o) executes: added-inputs include/a.h is new and may shadow an input its recipe found",
        COMMAND,
    ]


@pytest.mark.project("reasons")
def test_a_new_file_that_dropped_the_record_of_a_rule_not_reached_is_named_later(
    root: Path, fac: Fac
) -> None:
    fac("compile")
    (root / "include").mkdir()
    (root / "include" / "a.h").write_text("int shadow;\n")
    fac("stamp")

    result = fac("-v", "compile")

    assert result.err.splitlines()[:2] == [
        "fac: rule 'compile' (build/a.o) executes: added-inputs include/a.h is new and may shadow an input its recipe found",
        COMMAND,
    ]


@pytest.mark.project("shadowed_meanwhile")
def test_a_file_new_while_the_rule_last_executed_that_left_it_unrecorded_is_named(
    fac: Fac,
) -> None:
    fac("-j2")

    result = fac("-v", "-j2")

    assert result.err.splitlines() == [
        "fac: rule 'compile' (build/main.o) executes: added-inputs build/gen/config.h is new and may shadow an input its recipe found",
        "Finished in <elapsed>. Executed 1 rule. 2 outputs up to date.",
    ]


@pytest.mark.project("new_in_directory_output")
def test_a_file_new_in_a_directory_output_during_the_build_that_dropped_the_record_is_named(
    root: Path, fac: Fac
) -> None:
    fac()
    edit(root / "fac.py", 'GENERATED = ["version.h"]', 'GENERATED = ["version.h", "config.h"]')

    result = fac("-v", "-j1")

    assert result.err.splitlines() == [
        "fac: rule 'generate' (build/gen) executes: code",
        "fac: rule 'compile' (build/main.o) executes: added-inputs build/gen/config.h is new and may shadow an input its recipe found",
        "Finished in <elapsed>. Executed 2 rules.",
    ]


@pytest.mark.project("new_in_directory_output")
def test_a_file_new_in_a_directory_output_that_dropped_the_record_of_a_rule_not_reached_is_named_later(
    root: Path, fac: Fac
) -> None:
    fac()
    edit(root / "fac.py", 'GENERATED = ["version.h"]', 'GENERATED = ["version.h", "config.h"]')
    fac("generate")

    result = fac("-v", "compile")

    assert result.err.splitlines() == [
        "fac: rule 'compile' (build/main.o) executes: added-inputs build/gen/config.h is new and may shadow an input its recipe found",
        "Finished in <elapsed>. Executed 1 rule. 1 output up to date.",
    ]


@pytest.mark.project("rewrites_input")
def test_a_rule_left_unrecorded_names_the_input_that_changed_while_it_last_executed(
    fac: Fac,
) -> None:
    first = fac("-v")
    second = fac("-v")

    assert first.err.splitlines()[0] == "fac: rule 'tidy' (build/a.txt) executes: first-run"
    assert second.err.splitlines()[0] == (
        "fac: rule 'tidy' (build/a.txt) executes: inputs a.txt, which changed while its recipe last executed"
    )


@pytest.mark.project("reasons")
def test_a_task_names_no_reason(fac: Fac) -> None:
    result = fac("-v", "show")

    assert result.err.splitlines() == [COMMAND, "Finished in <elapsed>. Executed 1 task."]


@pytest.mark.project("reasons")
def test_without_v_no_reason_is_named(fac: Fac) -> None:
    result = fac("compile")

    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"

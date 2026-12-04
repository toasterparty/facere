"""--check prints which rules a build would execute and why, and which may execute once those do, executing nothing and leaving the state as a build would find it."""

from pathlib import Path

import pytest

from ..helpers import Fac, edit

A = "rule 'a' (build/a.txt)"
B = "rule 'b' (build/b.txt)"
C = "rule 'c' (build/c.txt)"


@pytest.mark.project("chain")
def test_a_fresh_tree_names_the_first_rule_stale_and_the_rest_after_it(
    root: Path, fac: Fac
) -> None:
    result = fac("--check", "c")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        f"stale: {A}: first-run",
        f"after: {B}: after {A}",
        f"after: {C}: after {A}",
    ]
    assert result.err == "Finished in <elapsed>. 1 rule stale.\n"
    assert not (root / "build" / "a.txt").exists()


@pytest.mark.project("chain")
def test_rules_beside_a_stale_rule_are_checked_too(fac: Fac) -> None:
    result = fac("--check")

    assert result.out.splitlines() == [
        f"stale: {A}: first-run",
        "stale: rule 'other' (build/other.txt): first-run",
        f"after: {B}: after {A}",
        f"after: {C}: after {A}",
    ]
    assert result.err == "Finished in <elapsed>. 2 rules stale.\n"


@pytest.mark.project("chain")
def test_after_a_build_nothing_is_stale(fac: Fac) -> None:
    fac()

    result = fac("--check")

    assert result.status == 0, result.err
    assert result.out == ""
    assert result.err == "Finished in <elapsed>. 4 outputs up to date.\n"


@pytest.mark.project("chain")
def test_an_edited_input_is_named(root: Path, fac: Fac) -> None:
    fac()
    (root / "a.txt").write_text("edited\n")

    result = fac("--check")

    assert result.out.splitlines() == [
        f"stale: {A}: inputs a.txt",
        f"after: {B}: after {A}",
        f"after: {C}: after {A}",
    ]
    assert result.err == "Finished in <elapsed>. 1 rule stale. 1 output up to date.\n"


@pytest.mark.project("chain")
def test_a_rule_reached_only_from_its_current_upstream_is_stale_itself(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "build" / "b.txt").write_text("tampered")

    result = fac("--check", "c")

    assert result.out.splitlines() == [
        f"stale: {B}: outputs build/b.txt",
        f"after: {C}: after {B}",
    ]


@pytest.mark.project("chain")
def test_a_task_reaches_the_rules_it_inputs_and_is_not_itself_listed(fac: Fac) -> None:
    result = fac("--check", "ship")

    assert result.status == 0, result.err
    assert result.out.splitlines() == [
        f"stale: {A}: first-run",
        f"after: {B}: after {A}",
        f"after: {C}: after {A}",
    ]
    assert "shipped" not in result.out


@pytest.mark.project("sources")
def test_an_input_missing_fails_with_status_1(root: Path, fac: Fac) -> None:
    (root / "cc.version").unlink()

    result = fac("--check")

    assert result.status == 1
    assert result.out == ""
    lines = result.err.splitlines()
    # The rules fail in either order, and the first prints the signature's traceback.
    assert sorted(line for line in lines if line.startswith("fac.py:")) == [
        "fac.py:18:2: error: rule 'compile' (build/a.o) failed: the signature of its input cc raised FileNotFoundError",
        "fac.py:18:2: error: rule 'compile' (build/b.o) failed: the signature of its input cc raised FileNotFoundError",
    ]
    assert lines[-1] == "Failed after <elapsed>."


@pytest.mark.project("chain")
def test_a_check_leaves_what_the_next_build_executes_unchanged(root: Path, fac: Fac) -> None:
    fac()
    (root / "a.txt").write_text("edited\n")

    fac("--check")
    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 3 rules. 1 output up to date.\n"
    assert (root / "build" / "c.txt").read_text() == "edited\n"


@pytest.mark.project("shadowing")
def test_a_check_leaves_a_new_output_new_for_the_next_build(root: Path, fac: Fac) -> None:
    fac()
    edit(
        root / "fac.py",
        "# More rules.",
        '@fac.rule\ndef generate(header: fac.Output = fac.out("gen/config.h")):\n    fac.write_text(header, "generated")',
    )

    check = fac("--check")
    result = fac("-v", "-j1")

    assert check.out.splitlines() == [
        "stale: rule 'compile' (build/main.o): added-inputs build/gen/config.h is new and may shadow an input its recipe found",
        "stale: rule 'generate' (build/gen/config.h): first-run",
    ]
    assert result.err.splitlines() == [
        "fac: rule 'compile' (build/main.o) executes: added-inputs build/gen/config.h is new and may shadow an input its recipe found",
        "fac: rule 'generate' (build/gen/config.h) executes: first-run",
        "Finished in <elapsed>. Executed 2 rules.",
    ]


@pytest.mark.project("shadowing")
def test_a_check_leaves_a_new_file_new_for_the_next_build(root: Path, fac: Fac) -> None:
    fac()
    (root / "vendor").mkdir()
    (root / "vendor" / "config.h").write_text("int vendored;\n")

    check = fac("--check")
    result = fac()

    assert check.out.splitlines() == [
        "stale: rule 'compile' (build/main.o): added-inputs vendor/config.h is new and may shadow an input its recipe found",
    ]
    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"


@pytest.mark.project("directory_output")
def test_a_check_leaves_a_file_new_in_a_directory_output_new_for_the_next_build(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "build" / "gen" / "config.h").write_text("by hand")

    check = fac("--check")
    result = fac("-v", "-j1")

    assert check.out.splitlines() == [
        "stale: rule 'generate' (build/gen): outputs build/gen",
        "after: rule 'compile' (build/main.o): after rule 'generate' (build/gen)",
    ]
    assert result.err.splitlines() == [
        "fac: rule 'generate' (build/gen) executes: outputs build/gen",
        "fac: rule 'compile' (build/main.o) executes: added-inputs build/gen/config.h is new and may shadow an input its recipe found",
        "Finished in <elapsed>. Executed 2 rules.",
    ]


@pytest.mark.project("sources")
def test_a_virtual_source_is_signed_once(root: Path, fac: Fac) -> None:
    result = fac("--check")

    assert result.status == 0, result.err
    assert (root / "calls.txt").read_text() == "cc\n"
    assert result.out.splitlines() == [
        "stale: rule 'compile' (build/a.o): first-run",
        "stale: rule 'compile' (build/b.o): first-run",
    ]


@pytest.mark.project("chain")
def test_check_with_another_query_flag_fails(fac: Fac) -> None:
    result = fac("--check", "--list")

    assert result.status == 2

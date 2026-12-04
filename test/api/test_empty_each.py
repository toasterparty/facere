"""A rule whose each= is empty defines no rule, but its name still names a target that builds nothing."""

from pathlib import Path

import pytest

from ..helpers import Fac


@pytest.mark.project("empty_rule")
def test_naming_a_rule_with_an_empty_each_executes_nothing(root: Path, fac: Fac) -> None:
    result = fac("pages")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. No work to do.\n"
    assert not (root / "build").exists()
    assert not (root / "build" / "real.txt").exists()


@pytest.mark.project("empty_rule")
def test_an_empty_each_name_beside_another_target_builds_only_the_other(
    root: Path, fac: Fac
) -> None:
    result = fac("pages", "real")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert (root / "build" / "real.txt").read_text() == "real"


@pytest.mark.project("empty_default_rule")
def test_a_default_rule_with_an_empty_each_builds_nothing(root: Path, fac: Fac) -> None:
    result = fac()

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. No work to do.\n"
    assert sorted(path.name for path in root.iterdir()) == ["fac.py"]


@pytest.mark.project("empty_default_rule")
def test_naming_a_default_rule_with_an_empty_each_executes_nothing(fac: Fac) -> None:
    result = fac("pages")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. No work to do.\n"


@pytest.mark.project("empty_rule")
def test_a_misspelled_name_is_still_an_unknown_target_listing_the_empty_rule(fac: Fac) -> None:
    result = fac("page")

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac: error: unknown target 'page'",
        "fac: note: names: pages, real",
        "Failed after <elapsed>.",
    ]

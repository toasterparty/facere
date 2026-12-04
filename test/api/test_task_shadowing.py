"""A file a task adds under the root is new to the shadowing check, though the task's batch executed a rule first."""

from pathlib import Path

import pytest

from ..helpers import Fac


@pytest.mark.project("searching")
def test_a_header_a_task_adds_after_a_rule_shadows_for_the_batch_after_the_task(
    root: Path, fac: Fac
) -> None:
    assert fac("compile").status == 0

    assert fac("other", "add_header", "compile").status == 0

    assert (root / "build" / "a.o").read_text() == "a local"


@pytest.mark.project("searching")
def test_a_header_a_task_adds_after_a_rule_shadows_for_a_later_invocation(
    root: Path, fac: Fac
) -> None:
    assert fac("compile").status == 0

    assert fac("other", "add_header").status == 0

    assert fac("compile").err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert (root / "build" / "a.o").read_text() == "a local"

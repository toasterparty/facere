"""Why a rule executes, as -v names it, from the engine's verdict alone, without a project."""

import pytest

from facere._engine import Reason, Verdict
from facere._reasons import Explanation, ReasonWord, explain, format_explanation

DECLARED = ("src/a.c", "virtual:0123/")


def _show(key: str) -> str:
    return "table[a]" if key == "virtual:0123/" else key


def _explain(
    verdict: Verdict,
    moved: tuple[str, ...] = (),
    shadowed_by: str | None = None,
    changed_values: tuple[str, ...] | None = None,
) -> Explanation | None:
    return explain(verdict, DECLARED, moved, shadowed_by, changed_values, _show)


@pytest.mark.parametrize("reason", [Reason.CURRENT, Reason.INPUT_MISSING])
def test_a_rule_that_does_not_execute_has_no_explanation(reason: Reason) -> None:
    assert _explain(Verdict(reason, "src/a.c")) is None


def test_always_names_no_change() -> None:
    assert _explain(Verdict(Reason.ALWAYS)) == Explanation(ReasonWord.ALWAYS, "")


def test_a_changed_step_whose_code_changed_is_code() -> None:
    assert _explain(Verdict(Reason.STEP_CHANGED)) == Explanation(ReasonWord.CODE, "")


def test_a_changed_step_whose_code_held_names_each_changed_value() -> None:
    explanation = _explain(Verdict(Reason.STEP_CHANGED), changed_values=("cflags", "env"))

    assert explanation == Explanation(ReasonWord.VALUES, "cflags, env")


def test_no_record_and_nothing_else_known_is_a_first_run() -> None:
    assert _explain(Verdict(Reason.NO_TRACE)) == Explanation(ReasonWord.FIRST_RUN, "")


def test_no_record_after_inputs_moved_during_the_last_execution_names_those_inputs() -> None:
    explanation = _explain(Verdict(Reason.NO_TRACE), moved=("src/a.c", "src/b.c"))

    assert explanation == Explanation(
        ReasonWord.INPUTS, "src/a.c, src/b.c, which changed while its recipe last executed"
    )


def test_no_record_after_a_new_file_shadowed_it_names_that_file() -> None:
    explanation = _explain(Verdict(Reason.NO_TRACE), shadowed_by="build/inc/a.h")

    assert explanation == Explanation(
        ReasonWord.ADDED_INPUTS, "build/inc/a.h is new and may shadow an input its recipe found"
    )


def test_moved_inputs_outrank_a_shadowing_file() -> None:
    explanation = _explain(Verdict(Reason.NO_TRACE), moved=("src/a.c",), shadowed_by="a.h")

    assert explanation is not None
    assert explanation.word is ReasonWord.INPUTS


@pytest.mark.parametrize(("key", "shown"), [("src/a.c", "src/a.c"), ("virtual:0123/", "table[a]")])
def test_a_changed_declared_or_virtual_input_is_inputs_naming_it(key: str, shown: str) -> None:
    assert _explain(Verdict(Reason.INPUT_CHANGED, key)) == Explanation(ReasonWord.INPUTS, shown)


def test_a_changed_input_the_recipe_reported_is_added_inputs_naming_it() -> None:
    explanation = _explain(Verdict(Reason.INPUT_CHANGED, "src/a.h"))

    assert explanation == Explanation(ReasonWord.ADDED_INPUTS, "src/a.h")


def test_a_changed_output_is_outputs_naming_it() -> None:
    explanation = _explain(Verdict(Reason.OUTPUT_CHANGED, "virtual:0123/"))

    assert explanation == Explanation(ReasonWord.OUTPUTS, "table[a]")


def test_the_line_holds_the_label_and_word_then_the_detail_where_there_is_one() -> None:
    label = "rule 'cc' (build/a.o)"

    assert format_explanation(label, Explanation(ReasonWord.INPUTS, "src/a.c")) == (
        "fac: rule 'cc' (build/a.o) executes: inputs src/a.c"
    )
    assert format_explanation(label, Explanation(ReasonWord.ALWAYS, "")) == (
        "fac: rule 'cc' (build/a.o) executes: always"
    )

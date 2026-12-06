"""Why a rule executes, as -v names it: one word from a fixed set, then what changed."""

import enum
from collections.abc import Callable, Collection, Sequence
from typing import NamedTuple

from facere._engine import Reason, Verdict


class ReasonWord(enum.StrEnum):
    """Why a rule executes, in one word, as `doc/maintainer/design/command-line.md` lists them."""

    CODE = "code"
    VALUES = "values"
    INPUTS = "inputs"
    ADDED_INPUTS = "added-inputs"
    OUTPUTS = "outputs"
    ALWAYS = "always"
    FIRST_RUN = "first-run"


class Explanation(NamedTuple):
    """Why a rule executes: its `word`, and `detail`, what changed as messages show it, or empty where the word says it all."""

    word: ReasonWord
    detail: str


def explain(
    verdict: Verdict,
    declared_inputs: Collection[str],
    moved: Sequence[str],
    shadowed_by: str | None,
    changed_values: Sequence[str] | None,
    show: Callable[[str], str],
) -> Explanation | None:
    """Return why a rule whose check gave `verdict` executes, or None where it doesn't. `declared_inputs` holds the engine keys of its inputs, virtual ones and virtual sources included, so a changed key outside them is one its recipe reported; `moved` holds the inputs that changed while its recipe last executed, which left it unrecorded, and `shadowed_by` the new file that dropped its record, if any. `changed_values` names each value and setting whose part of the fingerprint changed, as find_changed_values gives them, None where its code changed. `show` gives how messages show an engine key."""
    reason = verdict.reason
    if reason is Reason.CURRENT or reason is Reason.INPUT_MISSING:
        return None
    if reason is Reason.ALWAYS:
        return Explanation(ReasonWord.ALWAYS, "")
    if reason is Reason.STEP_CHANGED:
        if changed_values is None or not changed_values:
            return Explanation(ReasonWord.CODE, "")
        return Explanation(ReasonWord.VALUES, ", ".join(changed_values))
    if reason is Reason.NO_TRACE:
        return _explain_no_trace(moved, shadowed_by, show)
    assert verdict.key is not None, f"{reason} names the key that decided it"
    if reason is Reason.OUTPUT_CHANGED:
        return Explanation(ReasonWord.OUTPUTS, show(verdict.key))
    assert reason is Reason.INPUT_CHANGED
    if verdict.key in declared_inputs:
        return Explanation(ReasonWord.INPUTS, show(verdict.key))
    return Explanation(ReasonWord.ADDED_INPUTS, show(verdict.key))


def _explain_no_trace(
    moved: Sequence[str], shadowed_by: str | None, show: Callable[[str], str]
) -> Explanation:
    if moved:
        paths = ", ".join(show(path) for path in moved)
        return Explanation(
            ReasonWord.INPUTS, f"{paths}, which changed while its recipe last executed"
        )
    if shadowed_by is not None:
        detail = f"{show(shadowed_by)} is new and may shadow an input its recipe found"
        return Explanation(ReasonWord.ADDED_INPUTS, detail)
    return Explanation(ReasonWord.FIRST_RUN, "")


def format_explanation(label: str, explanation: Explanation) -> str:
    """Return the line naming why the rule shown as `label` executes."""
    return f"fac: {label} executes: {format_reason(explanation)}"


def format_reason(explanation: Explanation) -> str:
    """Return the word of `explanation`, then its detail, where it has one."""
    word = explanation.word
    return f"{word} {explanation.detail}" if explanation.detail else word

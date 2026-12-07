"""Stores and their virtual outputs, beyond what the many-rows and http-api examples show: what collection rejects, and how a store or a recipe that misbehaves fails the invocation."""

import json
import signal
import sys
import threading
from collections.abc import Set as AbstractSet
from pathlib import Path

import pytest

from facere import _build, _engine, _state, _stores
from facere._collect import Project
from facere._observed import calc_watch_key

from ..helpers import Fac, closing_line, edit, mask_elapsed, start_fac, state_dir, wait_for

_POSIX_ONLY = pytest.mark.skipif(
    sys.platform == "win32", reason="these signals reach a process this way only on POSIX"
)


@pytest.mark.project("misdeclared")
def test_virtual_parameters_holding_what_their_annotation_rules_out_fail_collection(
    fac: Fac,
) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:21:2: error: parameter output is annotated fac.Output[fac.Virtual] but holds 'build/a.txt', not a fac.Virtual",
        "fac.py:26:2: error: parameter source is annotated fac.Input but holds fac.Virtual('about', store=Pages), not a path",
        "fac.py:31:2: error: parameter source is annotated fac.Input but holds the URI 's3://sales/2026.csv', not a path, and an input that is no file is a fac.Virtual",
        "fac.py:36:2: error: parameter output is annotated fac.Output[fac.Virtual] but holds the virtual source fac.Virtual('v1', fingerprint=len), which no rule writes, since Facere knows it only by its signature",
        "fac.py:41:2: error: task publish declares a fac.Input[fac.Virtual], which only a rule's record can track, since a task records nothing",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unhashable")
def test_virtual_outputs_whose_store_or_key_facere_cannot_hash_fail_collection(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:47:2: error: parameter output holds a fac.Virtual whose store, of type __fac__.Locked, Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "fac.py:52:2: error: parameter output holds a fac.Virtual whose store, of type __fac__.Unwritable, has no update method, though a store other than a FileStore has stamp, read, and update",
        "fac.py:57:2: error: parameter output holds a fac.Virtual whose key, of type list, can't be a dict's key",
        "fac.py:62:2: error: parameter output holds a fac.Virtual whose key, of type _thread.lock, Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("unhashable_sources")
def test_virtual_sources_whose_key_or_signature_function_facere_cannot_hash_fail_collection(
    fac: Fac,
) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:16:2: error: parameter source holds a fac.Virtual whose key, of type _thread.lock, Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "fac.py:24:2: error: parameter source holds a fac.Virtual whose fingerprint, of type __fac__.Signer, Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("conflicts")
def test_virtual_outputs_claimed_twice_unwritten_or_overwritten_as_a_file_fail_collection(
    fac: Fac,
) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:16:2: error: 2 rules output build/table.txt[a]",
        "fac.py:16:2: note: rule 'first' (build/table.txt[a]) outputs build/table.txt[a]",
        "fac.py:21:2: note: rule 'second' (build/table.txt[a]) outputs build/table.txt[a]",
        "fac.py:26:2: error: rule 'reader' (build/listing.txt) inputs build/table.txt[z], which no rule outputs, though a store is never a source, and an input no rule writes is a fac.Virtual given fingerprint=",
        "fac.py:31:2: error: rule 'whole' (build/table.txt) outputs build/table.txt, which holds the virtual outputs of a FileStore",
        "fac.py:16:2: note: rule 'first' (build/table.txt[a]) declares a virtual output of it",
        "fac.py:16:2: error: 2 FileStore values share the path build/table.txt",
        "fac.py:16:2: note: rule 'first' (build/table.txt[a]) declares a virtual output of one",
        "fac.py:36:2: note: rule 'other' (build/table.txt[b]) declares a virtual output of one",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("case_paths")
def test_file_stores_whose_paths_differ_only_in_case_fail_collection(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:16:2: error: 2 FileStore values share the path build/Table.txt, compared without case",
        "fac.py:16:2: note: rule 'upper' (build/Table.txt[a]) declares a virtual output of one",
        "fac.py:21:2: note: rule 'lower' (build/table.txt[b]) declares a virtual output of one",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("virtual_cycle")
def test_rules_reading_each_others_virtual_outputs_fail_as_a_cycle(fac: Fac) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:17:2: error: dependency cycle: rule 'ping' (build/table.txt[a]) -> rule 'pong' (build/table.txt[b]) -> rule 'ping' (build/table.txt[a])",
        "fac.py:17:2: note: rule 'ping' (build/table.txt[a]) inputs build/table.txt[b], which rule 'pong' (build/table.txt[b]) outputs",
        "fac.py:22:2: note: rule 'pong' (build/table.txt[b]) inputs build/table.txt[a], which rule 'ping' (build/table.txt[a]) outputs",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("whole_file_cycle")
def test_a_rule_writing_to_a_file_store_whose_whole_file_its_input_reads_fails_as_a_cycle(
    fac: Fac,
) -> None:
    result = fac()

    assert result.status == 2
    assert result.err.splitlines() == [
        "fac.py:15:2: error: dependency cycle: rule 'row' (build/table.txt[a]) -> rule 'shout' (build/shout.txt) -> rule 'row' (build/table.txt[a])",
        "fac.py:15:2: note: rule 'row' (build/table.txt[a]) inputs build/shout.txt, which rule 'shout' (build/shout.txt) outputs",
        "fac.py:23:2: note: rule 'shout' (build/shout.txt) inputs build/table.txt, which holds build/table.txt[a], which rule 'row' (build/table.txt[a]) outputs",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("memo")
def test_a_store_whose_stamp_raises_fails_the_invocation_naming_the_store_and_method(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "raise-stamp").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "RuntimeError: stamp refused",
        "fac.py:47:2: error: store Memo failed: its stamp raised RuntimeError",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("memo")
def test_a_store_whose_update_raises_leaves_its_rules_to_execute_again(
    root: Path, fac: Fac
) -> None:
    fac()
    edit(root / "fac.py", '"alpha"', '"ALPHA"')
    (root / "raise-update").touch()

    failed = fac()
    (root / "raise-update").unlink()
    retried = fac()

    assert failed.status == 1
    assert failed.err.splitlines()[-3:] == [
        "RuntimeError: update refused",
        "fac.py:47:2: error: store Memo failed: its update raised RuntimeError",
        "Failed after <elapsed>. Executed 2 rules. 1 output up to date.",
    ]
    assert retried.err == "Finished in <elapsed>. Executed 1 rule. 2 outputs up to date.\n"
    assert json.loads((root / "memo.json").read_text()) == {"a": "ALPHA", "b": "beta"}


@pytest.mark.project("memo")
def test_a_read_that_disagrees_with_what_was_written_fails_the_round_trip(
    root: Path, fac: Fac
) -> None:
    (root / "garble-read").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines()[-2:] == [
        "fac.py:47:2: error: store Memo failed: its read returned note[a], which differs from what was written",
        "Failed after <elapsed>. Executed 3 rules.",
    ]


@pytest.mark.project("memo")
def test_an_update_that_disturbs_a_virtual_output_it_was_not_given_fails_the_round_trip(
    root: Path, fac: Fac
) -> None:
    fac()
    edit(root / "fac.py", '"alpha"', '"ALPHA"')
    (root / "drop-update").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:47:2: error: store Memo failed: its read found note[b] changed, though no rule wrote it",
        "Failed after <elapsed>. Executed 2 rules. 1 output up to date.",
    ]


@pytest.mark.project("memo")
def test_fac_read_of_a_value_not_in_memory_calls_the_store_unchecked_for_undeclared_paths(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "separator.txt").write_text(" & ")

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 1 rule. 2 outputs up to date.\n"
    assert (root / "build" / "joined.txt").read_text() == "a=alpha & b=beta"


@pytest.mark.project("memo")
def test_a_store_method_that_changes_an_attribute_fails_the_invocation(
    root: Path, fac: Fac
) -> None:
    (root / "move-update").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:47:2: error: store Memo failed: its update changed an attribute of the store",
        "Failed after <elapsed>. Executed 3 rules.",
    ]


@pytest.mark.project("memo")
def test_a_recipe_succeeding_without_writing_its_virtual_output_fails(fac: Fac) -> None:
    result = fac("forgetful")

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:66:2: error: rule 'forgetful' (forgetful[c]) failed: its recipe succeeded without writing forgetful[c]",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("tampered")
def test_a_recipe_succeeding_without_writing_a_virtual_output_its_store_still_holds_fails(
    root: Path, fac: Fac
) -> None:
    (root / "switch.txt").write_text("on")
    fac("fickle")
    (root / "switch.txt").write_text("off")

    result = fac("fickle")

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:62:2: error: rule 'fickle' (build/table.txt[f]) failed: its recipe succeeded without writing build/table.txt[f]",
        "Failed after <elapsed>.",
    ]
    assert (root / "build" / "table.txt").read_text() == "f=on\n"


@pytest.mark.project("memo")
def test_fac_write_of_a_value_facere_cannot_hash_fails_the_recipe(fac: Fac) -> None:
    result = fac("unhashable_value")

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "TypeError: fac.write got a value of type _thread.lock, which Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "fac.py:71:2: error: rule 'unhashable_value' (unhashable_value[d]) failed",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("memo")
def test_fac_read_of_a_virtual_output_the_rule_does_not_input_fails_the_recipe(fac: Fac) -> None:
    result = fac("undeclared")

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "ValueError: fac.read got fac.Virtual('a', store=Memo), which the rule declares as no fac.Input[fac.Virtual]",
        "fac.py:76:2: error: rule 'undeclared' (build/undeclared.txt) failed",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("memo")
def test_fac_read_in_a_task_fails_the_task(fac: Fac) -> None:
    result = fac("peek")

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "RuntimeError: fac.read works only in the recipe of a rule, on the recipe's own thread, since a task records nothing",
        "fac.py:81:2: error: task 'peek' failed",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("copies")
def test_a_recipe_changing_a_value_after_fac_write_leaves_what_is_flushed_as_written(
    root: Path, fac: Fac
) -> None:
    result = fac("letters")

    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert json.loads((root / "shelf.json").read_text()) == {"letters": ["b", "a"]}


@pytest.mark.project("copies")
def test_a_recipe_sorting_a_list_fac_read_returned_leaves_what_is_flushed_as_written(
    root: Path, fac: Fac
) -> None:
    result = fac("sorted_letters")

    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert (root / "build" / "sorted.txt").read_text() == "a,b"
    assert json.loads((root / "shelf.json").read_text()) == {"letters": ["b", "a"]}


@pytest.mark.project("table")
def test_a_file_store_whose_read_raises_holds_no_virtual_outputs(root: Path, fac: Fac) -> None:
    table = root / "build" / "table.txt"
    fac()
    table.write_text("torn")

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert table.read_text() == "a=alpha\nb=beta\n"


@pytest.mark.project("table")
def test_a_file_store_keeps_the_rows_no_rule_declares_after_those_that_one_does(
    root: Path, fac: Fac
) -> None:
    table = root / "build" / "table.txt"
    fac()
    table.write_text("z=zeta\na=alpha\nb=beta\n")
    edit(root / "fac.py", '"alpha"', '"ALPHA"')

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 1 rule. 1 output up to date.\n"
    assert table.read_text() == "a=ALPHA\nb=beta\nz=zeta\n"


@pytest.mark.project("two_stores")
def test_the_rows_of_one_rule_execute_again_only_where_the_store_they_write_to_changed(
    root: Path, fac: Fac
) -> None:
    fac()
    edit(root / "fac.py", "{text.upper()}", "{text.upper()!s}")

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 2 rules. 1 output up to date.\n"
    assert (root / "build" / "shouting.txt").read_text() == "b=BETA\nc=GAMMA\n"


@pytest.mark.project("table")
def test_a_recipe_opening_a_file_store_it_writes_nothing_to_fails(fac: Fac) -> None:
    fac()

    result = fac("peek")

    assert result.status == 1
    assert result.err.splitlines()[-2:] == [
        "fac.py:30:2: error: rule 'peek' (build/peek.txt) failed: its recipe opened build/table.txt, which no fac.Input parameter declares",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("table")
@pytest.mark.parametrize("target", ["build/table.txt", "./build//table.txt"])
def test_a_file_store_path_target_builds_every_rule_writing_to_it(fac: Fac, target: str) -> None:
    assert fac(target).err == "Finished in <elapsed>. Executed 2 rules.\n"


@pytest.mark.project("table")
@pytest.mark.parametrize(
    "target", ["build/table.txt[b]", "./build/../build/table.txt[b]", "build\\table.txt[b]"]
)
def test_a_virtual_output_target_builds_the_one_rule_writing_it(
    root: Path, fac: Fac, target: str
) -> None:
    result = fac(target)

    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert (root / "build" / "table.txt").read_text() == "b=beta\n"


@pytest.mark.project("table")
def test_a_rule_inputting_a_file_store_path_reads_every_value_written_to_it(
    root: Path, fac: Fac
) -> None:
    built = fac("shout")
    current = fac("shout")
    edit(root / "fac.py", '"alpha"', '"ALPHA!"')
    edited = fac("shout")

    assert built.err == "Finished in <elapsed>. Executed 3 rules.\n"
    assert current.err == "Finished in <elapsed>. No work to do. 3 outputs up to date.\n"
    assert edited.err == "Finished in <elapsed>. Executed 2 rules. 1 output up to date.\n"
    assert (root / "build" / "shout.txt").read_text() == "A=ALPHA!\nB=BETA\n"


@pytest.mark.project("table")
def test_a_path_target_ending_in_brackets_builds_the_rule_outputting_that_path(
    root: Path, fac: Fac
) -> None:
    result = fac("build/app/[slug]")

    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert (root / "build" / "app" / "[slug]").read_text() == "slug"


@pytest.mark.project("odd")
def test_keep_going_executes_no_task_after_a_store_failed_to_take_its_rules_values(
    root: Path, fac: Fac
) -> None:
    (root / "raise-update").touch()

    result = fac("-k", "publish")

    assert result.status == 1
    assert result.out == ""
    assert result.err.splitlines()[-3:] == [
        "RuntimeError: update refused",
        "fac.py:42:2: error: store Odd failed: its update raised RuntimeError",
        "Failed after <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("odd")
def test_a_store_whose_read_returns_no_mapping_fails_the_invocation(root: Path, fac: Fac) -> None:
    (root / "list-read").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:42:2: error: store Odd failed: its read returned a list, not a mapping",
        "Failed after <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("odd")
def test_a_store_whose_read_returns_a_value_facere_cannot_hash_fails_the_invocation(
    root: Path, fac: Fac
) -> None:
    (root / "lock-read").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:42:2: error: store Odd failed: its read returned pair[a] as a value of type _thread.lock, which Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "Failed after <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("odd")
def test_a_read_leaving_out_what_was_written_fails_the_round_trip(root: Path, fac: Fac) -> None:
    (root / "empty-read").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:42:2: error: store Odd failed: its read left out pair[a], which was written",
        "Failed after <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("odd")
def test_a_rule_whose_one_store_fails_keeps_the_other_store_written_and_executes_again(
    root: Path, fac: Fac
) -> None:
    # The stamp fails after the update, so the failing store holds the value too.
    (root / "lock-stamp").touch()

    failed = fac()
    table = (root / "build" / "table.txt").read_text()
    (root / "lock-stamp").unlink()
    retried = fac()

    assert failed.status == 1
    assert failed.err.splitlines() == [
        "fac.py:42:2: error: store Odd failed: its stamp returned a value of type _thread.lock, which Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "Failed after <elapsed>. Executed 1 rule.",
    ]
    assert table == "a=alpha\n"
    assert retried.err == "Finished in <elapsed>. Executed 1 rule.\n"


@pytest.mark.project("drifting")
def test_a_store_method_giving_the_store_an_attribute_facere_cannot_hash_fails_the_invocation(
    root: Path, fac: Fac
) -> None:
    (root / "lock-update").touch()

    result = fac()

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:51:2: error: store Drifting failed: its update changed an attribute of the store",
        "Failed after <elapsed>. Executed 2 rules.",
    ]


@pytest.mark.project("drifting")
def test_a_read_returning_a_key_no_dict_can_hold_leaves_that_key_out(root: Path, fac: Fac) -> None:
    (root / "list-read").touch()

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert (root / "build" / "echo.txt").read_text() == "echo: alpha"


@pytest.mark.project("drifting")
def test_fac_read_of_a_value_a_stamp_missed_the_loss_of_fails_the_recipe(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "drifting.json").unlink()
    (root / "prefix.txt").write_text("again: ")

    result = fac()

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "LookupError: note[a] holds no value",
        "fac.py:56:2: error: rule 'echo' (build/echo.txt) failed",
        "Failed after <elapsed>. 1 output up to date.",
    ]


@pytest.mark.project("reverting")
def test_a_virtual_input_changed_during_its_reader_s_recipe_and_back_executes_the_reader_again(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "prefix.txt").write_text("again: ")
    (root / "revert").touch()
    reverted = fac()
    assert reverted.err == "Finished in <elapsed>. Executed 1 rule. 1 output up to date.\n"
    assert (root / "build" / "echo.txt").read_text() == "again: b"

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 1 rule. 1 output up to date.\n"
    assert (root / "build" / "echo.txt").read_text() == "again: a"


@pytest.mark.project("torn")
def test_a_file_store_whose_read_raises_after_facere_wrote_it_fails_the_invocation(
    fac: Fac,
) -> None:
    result = fac()

    assert result.status == 1
    # The line above names the ValueError in words that vary across Python versions.
    assert result.err.splitlines()[-2:] == [
        "fac.py:21:2: error: store build/table.txt failed: its read raised ValueError",
        "Failed after <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("torn")
def test_keep_going_executes_no_rule_reading_a_file_store_whose_flush_failed(
    root: Path, fac: Fac
) -> None:
    result = fac("-k", "shout")

    assert result.status == 1
    assert result.err.splitlines()[-2:] == [
        "fac.py:21:2: error: store build/table.txt failed: its read raised ValueError",
        "Failed after <elapsed>. Executed 1 rule.",
    ]
    assert not (root / "build" / "shout.txt").exists()


def _read_store_calls(root: Path) -> list[str]:
    """Return the store methods the flush fixture called, in order."""
    return (root / "calls.txt").read_text().splitlines()


@pytest.mark.project("flush")
def test_a_flush_calls_update_then_stamp_then_read_and_the_check_at_the_end_stamps_again(
    root: Path, fac: Fac
) -> None:
    fac("note")

    assert _read_store_calls(root) == ["log.update", "log.stamp", "log.read", "log.stamp"]


@pytest.mark.project("flush")
def test_a_rule_inputting_a_file_store_path_flushes_that_store_alone_before_it(
    root: Path, fac: Fac
) -> None:
    fac("shout", "note")

    assert _read_store_calls(root) == [
        "table.write",
        "table.read",
        "shout",
        "log.update",
        "log.stamp",
        "log.read",
        "log.stamp",
    ]


class _StallingLock:
    """A lock whose holder, once `stalling` names its thread, waits just after giving it back until `resume` is set, so another thread takes the lock first."""

    def __init__(self, resume: threading.Event) -> None:
        self._lock = threading.Lock()
        self._resume = resume
        self.stalling: int | None = None

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return self._lock.acquire(blocking, timeout)

    def locked(self) -> bool:
        return self._lock.locked()

    def release(self) -> None:
        self._lock.release()
        if self.stalling == threading.get_ident():
            self.stalling = None
            self._resume.wait(timeout=30)

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_: object) -> None:
        self.release()


@pytest.mark.project("flush")
def test_a_file_store_flushed_for_a_rule_inputting_its_path_holds_the_value_of_the_writer_settled_last(
    root: Path, fac: Fac, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The worker given the last writer's Built stalls once it gives the builder's mutex back, until
    # the other worker, checking `shout`, starts the FileStore's flush: the order a slow thread risks.
    flushing = threading.Event()
    mutex = _StallingLock(flushing)
    builts = 0
    init = _build._Builder.__init__
    poll = _engine.Engine.poll
    flush = _stores.StoreBatch.flush

    def init_stalling(
        self: _build._Builder,
        invocation: _build.Invocation,
        project: Project,
        *,
        is_dry: bool = False,
    ) -> None:
        init(self, invocation, project, is_dry=is_dry)
        self._mutex = mutex  # ty: ignore[invalid-assignment]
        self._wake = threading.Condition(mutex)  # ty: ignore[invalid-argument-type]

    def poll_stalling(self: _engine.Engine) -> _engine.Event:
        nonlocal builts
        event = poll(self)
        if type(event) is _engine.Built:
            builts += 1
            if builts == 2:
                mutex.stalling = threading.get_ident()
        return event

    def flush_noting(
        self: _stores.StoreBatch, stores: AbstractSet[str] | None = None
    ) -> _stores.Flushed:
        if stores is not None:
            flushing.set()
        return flush(self, stores)

    monkeypatch.setattr(_build._Builder, "__init__", init_stalling)
    monkeypatch.setattr(_engine.Engine, "poll", poll_stalling)
    monkeypatch.setattr(_stores.StoreBatch, "flush", flush_noting)

    result = fac("-j2", "shout")

    assert flushing.is_set()
    assert result.err == "Finished in <elapsed>. Executed 3 rules.\n"
    assert (root / "build" / "shout.txt").read_text() == "A=FIRST\nP=PAIR\n"


@pytest.mark.project("flush")
def test_a_failed_rule_s_values_are_dropped_and_those_of_the_rules_that_finished_written(
    root: Path, fac: Fac
) -> None:
    failed = fac("-k", "note", "broken")
    current = fac("note")

    assert failed.status == 1
    assert failed.err.splitlines()[-3:] == [
        "RuntimeError: broken",
        "fac.py:74:2: error: rule 'broken' (broken[c]) failed",
        "Failed after <elapsed>. Executed 2 rules.",
    ]
    assert json.loads((root / "log.json").read_text()) == {"a": "alpha", "b": "beta"}
    assert current.err == "Finished in <elapsed>. No work to do. 2 outputs up to date.\n"


@pytest.mark.project("flush")
def test_a_failed_flush_forgets_what_the_store_held_though_its_stamp_is_unchanged(
    root: Path, fac: Fac
) -> None:
    fac("note")
    edit(root / "fac.py", '"alpha"', '"ALPHA"')
    (root / "drop-update").touch()

    failed = fac("note")
    (root / "drop-update").unlink()
    retried = fac("note")

    assert failed.err.splitlines() == [
        "fac.py:58:2: error: store Log failed: its read found note[b] changed, though no rule wrote it",
        "Failed after <elapsed>. Executed 1 rule. 1 output up to date.",
    ]
    assert retried.err == "Finished in <elapsed>. Executed 2 rules.\n"
    assert json.loads((root / "log.json").read_text()) == {"a": "ALPHA", "b": "beta"}


@pytest.mark.project("flush")
def test_a_rule_writing_two_stores_stays_unrecorded_where_the_one_flushed_last_fails(
    root: Path, fac: Fac
) -> None:
    # `shout` flushes the FileStore before it, so `pair` waits on Log alone until the batch ends.
    (root / "raise-update").touch()

    failed = fac("shout")
    (root / "raise-update").unlink()
    retried = fac("shout")

    assert failed.status == 1
    assert failed.err.splitlines()[-3:] == [
        "RuntimeError: update refused",
        "fac.py:58:2: error: store Log failed: its update raised RuntimeError",
        "Failed after <elapsed>. Executed 3 rules.",
    ]
    assert retried.err == "Finished in <elapsed>. Executed 1 rule. 2 outputs up to date.\n"
    assert json.loads((root / "log.json").read_text()) == {"p": "pair"}
    assert (root / "build" / "shout.txt").read_text() == "A=FIRST\nP=PAIR\n"


@pytest.mark.project("flush")
def test_a_rule_inputting_two_file_store_paths_reports_each_store_whose_flush_failed(
    fac: Fac,
) -> None:
    result = fac("join")

    assert result.status == 1
    assert [line for line in result.err.splitlines() if ": error: " in line] == [
        "fac.py:103:2: error: store build/left.txt failed: its write raised RuntimeError",
        "fac.py:108:2: error: store build/right.txt failed: its write raised RuntimeError",
    ]


@pytest.mark.project("tampered")
def test_a_file_store_s_virtual_output_changed_after_its_rule_finished_fails_the_invocation(
    fac: Fac,
) -> None:
    result = fac("row", "tamper")

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:52:2: error: rule 'row' (build/table.txt[a]) failed: its output build/table.txt[a] changed after it finished",
        "Failed after <elapsed>. Executed 1 task and 2 rules.",
    ]


@pytest.mark.project("tampered")
def test_a_virtual_output_changed_after_its_rule_finished_is_rebuilt_next(
    root: Path, fac: Fac
) -> None:
    fac("row", "tamper")

    assert fac("row").err == "Finished in <elapsed>. Executed 1 rule. 1 output up to date.\n"
    assert (root / "build" / "table.txt").read_text() == "a=alpha\nb=beta\n"


@pytest.mark.project("tampered")
def test_a_virtual_output_gone_after_its_rule_finished_passes(fac: Fac) -> None:
    result = fac("row", "clean")

    assert result.status == 0, result.err
    assert result.err == "Finished in <elapsed>. Executed 1 task and 2 rules.\n"


@pytest.mark.project("tampered")
def test_a_plain_store_s_virtual_output_changed_after_its_rule_finished_fails_the_invocation(
    fac: Fac,
) -> None:
    result = fac("note", "scribble")

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:57:2: error: rule 'note' (note[a]) failed: its output note[a] changed after it finished",
        "Failed after <elapsed>. Executed 1 task and 2 rules.",
    ]


@pytest.mark.project("tampered")
def test_a_virtual_output_of_a_store_giving_no_stamp_changed_after_its_rule_finished_fails(
    root: Path, fac: Fac
) -> None:
    (root / "unstamped").touch()

    result = fac("note", "scribble")

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:57:2: error: rule 'note' (note[a]) failed: its output note[a] changed after it finished",
        "Failed after <elapsed>. Executed 1 task and 2 rules.",
    ]


@pytest.mark.project("tampered")
def test_a_store_whose_stamp_raises_at_the_end_of_an_invocation_that_wrote_to_it_fails_it(
    fac: Fac,
) -> None:
    result = fac("note", "jam")

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "RuntimeError: jammed",
        "fac.py:57:2: error: store Notes failed: its stamp raised RuntimeError",
        "Failed after <elapsed>. Executed 1 task and 2 rules.",
    ]


@pytest.mark.project("tampered")
def test_lock_is_kept_where_a_store_holding_a_virtual_output_built_fails_its_check(
    root: Path, fac: Fac
) -> None:
    result = fac("note", "jam_and_release")

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "RuntimeError: fac.give_lock keeps the lock, since store Notes failed: its stamp raised RuntimeError",
        "fac.py:105:2: error: task 'jam_and_release' failed",
        "Failed after <elapsed>. Executed 2 rules.",
    ]
    assert not (root / "released.txt").exists()


@pytest.mark.project("tampered")
def test_a_store_whose_flush_failed_leaves_its_rules_virtual_outputs_unchecked(
    root: Path, fac: Fac
) -> None:
    (root / "source.txt").write_text("one")
    fac("fragile")
    (root / "source.txt").write_text("two")
    (root / "break-update").touch()

    result = fac("-k", "fragile", "release")

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "RuntimeError: broken",
        "fac.py:57:2: error: store Notes failed: its update raised RuntimeError",
        "Failed after <elapsed>. Executed 1 task and 1 rule.",
    ]
    assert (root / "released.txt").exists()


@pytest.mark.project("shadowed")
def test_a_file_new_in_a_directory_output_shadows_a_store_writer_s_record_awaiting_its_flush(
    fac: Fac,
) -> None:
    built = fac("-j1")
    shadowed = fac("-j1")

    assert built.err == "Finished in <elapsed>. Executed 3 rules.\n"
    # configure executes again and now finds the generated header, which nothing orders it after.
    assert shadowed.err.splitlines() == [
        "fac.py:25:2: error: rule 'configure' (build/table.txt[config]) failed: its recipe reported reading build/gen/config.h, though no fac.Input or fac.OrderOnly parameter orders it after the rule that outputs it",
        "fac.py:30:2: note: rule 'generate' (build/gen) outputs build/gen/config.h",
        "Failed after <elapsed>.",
    ]


def _read_calls(root: Path) -> list[str]:
    """Return the virtual sources the sources fixture's signature function was called for, in sorted order, since calls run concurrently."""
    calls = root / "calls.txt"
    return sorted(calls.read_text().splitlines()) if calls.exists() else []


@pytest.mark.project("sources")
def test_a_signature_is_called_once_per_invocation_however_many_rules_input_its_source(
    root: Path, fac: Fac
) -> None:
    built = fac()
    built_calls = _read_calls(root)
    current = fac()

    assert built.err == "Finished in <elapsed>. Executed 4 rules.\n"
    assert built_calls == ["cc", "ld"]
    assert current.err == "Finished in <elapsed>. No work to do. 4 outputs up to date.\n"
    assert _read_calls(root) == ["cc", "cc", "ld", "ld"]


@pytest.mark.project("sources")
def test_a_recipe_reaches_the_key_of_the_virtual_source_it_inputs(root: Path, fac: Fac) -> None:
    fac("link")

    assert (root / "build" / "app").read_text() == "linked by ld"


@pytest.mark.project("sources")
def test_no_signature_is_called_for_targets_whose_rules_input_no_virtual_source(
    root: Path, fac: Fac
) -> None:
    result = fac("readme")

    assert result.err == "Finished in <elapsed>. Executed 1 rule.\n"
    assert _read_calls(root) == []


@pytest.mark.project("sources")
def test_a_changed_signature_executes_again_exactly_the_rules_inputting_its_source(
    root: Path, fac: Fac
) -> None:
    fac()
    (root / "cc.version").write_text("2\n")

    result = fac()

    assert result.err == "Finished in <elapsed>. Executed 3 rules. 1 output up to date.\n"


@pytest.mark.project("sources")
def test_a_signature_that_raises_fails_every_rule_inputting_its_source(
    root: Path, fac: Fac
) -> None:
    (root / "cc.version").unlink()

    result = fac("-k", "-j", "1")

    assert result.status == 1
    assert result.err.splitlines()[-5:] == [
        "FileNotFoundError: [Errno 2] No such file or directory: 'cc.version'",
        "fac.py:23:2: error: rule 'compile' (build/a.o) failed: the signature of its input cc raised FileNotFoundError",
        "fac.py:23:2: error: rule 'compile' (build/b.o) failed: the signature of its input cc raised FileNotFoundError",
        "fac.py:23:2: error: rule 'compile' (build/c.o) failed: the signature of its input cc raised FileNotFoundError",
        "Failed after <elapsed>. Executed 1 rule.",
    ]


@pytest.mark.project("sources")
def test_a_signature_returning_a_value_facere_cannot_hash_fails_the_rule_inputting_its_source(
    fac: Fac,
) -> None:
    result = fac("locked")

    assert result.status == 1
    assert result.err.splitlines() == [
        "fac.py:54:2: error: rule 'locked' (build/locked.o) failed: the signature of its input cc returned a value of type _thread.lock, which Facere can't hash, since pickle can't take it apart: cannot pickle '_thread.lock' object",
        "Failed after <elapsed>.",
    ]


@pytest.mark.project("sources")
def test_a_watch_observes_the_files_a_rule_inputs_but_not_its_virtual_source(
    root: Path, fac: Fac
) -> None:
    fac("--watched", "link")

    loaded = _state.load_observation(
        str(state_dir(root / "build") / "state.db"), calc_watch_key(["link"])
    )
    assert loaded is not None
    assert sorted(loaded[1].files) == ["build/app", "fac.py"]


@pytest.mark.project("sources")
def test_a_signature_that_raises_is_called_and_printed_once_though_a_task_splits_the_targets(
    root: Path, fac: Fac
) -> None:
    (root / "cc.version").unlink()

    result = fac("-k", "build/a.o", "announce", "build/b.o")

    assert result.status == 1
    assert result.err.splitlines()[-4:] == [
        "FileNotFoundError: [Errno 2] No such file or directory: 'cc.version'",
        "fac.py:23:2: error: rule 'compile' (build/a.o) failed: the signature of its input cc raised FileNotFoundError",
        "fac.py:23:2: error: rule 'compile' (build/b.o) failed: the signature of its input cc raised FileNotFoundError",
        "Failed after <elapsed>. Executed 1 task.",
    ]
    assert _read_calls(root) == ["cc"]


@pytest.mark.project("sources")
def test_fac_read_of_a_virtual_source_fails_the_recipe(fac: Fac) -> None:
    result = fac("misread")

    assert result.status == 1
    assert result.err.splitlines()[-3:] == [
        "ValueError: fac.read got the virtual source fac.Virtual('cc', fingerprint=version), whose content Facere knows only by its signature",
        "fac.py:40:2: error: rule 'misread' (build/misread.txt) failed",
        "Failed after <elapsed>.",
    ]


@_POSIX_ONLY
@pytest.mark.project("stop")
def test_interrupt_writes_nothing_to_a_store_and_leaves_its_rules_to_execute_again(
    root: Path,
) -> None:
    process = start_fac(root)
    wait_for(root / "build" / "started")

    process.send_signal(signal.SIGINT)
    _, stderr = process.communicate(timeout=30)

    assert process.returncode == 130, stderr
    assert mask_elapsed(stderr) == (
        "fac.py:46:2: note: interrupted rule 'slow' (build/listing.txt)\n"
        "Interrupted after <elapsed>. Executed 1 rule.\n"
    )
    assert not (root / "build" / "table.txt").exists()
    (root / "go").touch()
    assert closing_line(root) == "Finished in <elapsed>. Executed 3 rules."


@_POSIX_ONLY
@pytest.mark.project("stop")
def test_graceful_stop_writes_what_the_rules_that_finished_set(root: Path) -> None:
    process = start_fac(root)
    wait_for(root / "build" / "started")

    process.send_signal(signal.SIGTERM)
    (root / "go").touch()
    _, stderr = process.communicate(timeout=30)

    assert process.returncode == 143, stderr
    assert mask_elapsed(stderr) == "Stopped after <elapsed>. Executed 2 rules.\n"
    assert (root / "build" / "table.txt").read_text() == "a=alpha\n"
    assert closing_line(root) == "Finished in <elapsed>. Executed 1 rule. 2 outputs up to date."

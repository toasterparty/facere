"""--json prints what --list and --check find as one JSON object, whose documented keys a caller may parse."""

import json
from pathlib import Path
from typing import Any

import pytest

from ..helpers import Fac

RULE_KEYS = {"id", "name", "kind", "doc", "default", "location", "inputs", "outputs"}
IDS = [
    "build/gen.h",
    "build/a.o",
    "build/rows.txt[a]",
    "build/rows.txt[b]",
    "build/note.log",
    "build/count.txt",
    "deploy",
]


def _load(fac: Fac, *args: str) -> dict[str, Any]:
    result = fac(*args)
    assert result.status == 0, result.err
    document = json.loads(result.out)
    assert isinstance(document, dict)
    return document


def _records(document: dict[str, Any]) -> list[dict[str, Any]]:
    records = document["records"]
    assert isinstance(records, list)
    return records


@pytest.mark.project("paths")
def test_list_holds_the_root_the_output_directory_and_a_record_per_rule_and_task(
    root: Path, fac: Fac
) -> None:
    document = _load(fac, "--list", "--json")

    assert document.keys() == {"root", "out", "records"}
    assert document["root"] == str(root)
    assert document["out"] == "build"
    records = _records(document)
    assert [record["id"] for record in records] == IDS
    assert [record["kind"] for record in records] == ["rule"] * 6 + ["task"]
    assert all(record.keys() == RULE_KEYS for record in records)


@pytest.mark.project("paths")
def test_a_rule_record_holds_its_declared_and_added_inputs(fac: Fac) -> None:
    fac("build/a.o")

    (record,) = _records(_load(fac, "--list", "--json", "build/a.o"))

    assert record == {
        "id": "build/a.o",
        "name": "compile",
        "kind": "rule",
        "doc": None,
        "default": False,
        "location": {"file": "fac.py", "line": 46, "column": 2},
        "inputs": [
            {"kind": "input", "path": "src/a.c"},
            {"kind": "order-only", "path": "build/gen.h"},
            {"kind": "added", "path": "src/a.h"},
        ],
        "outputs": [{"path": "build/a.o"}],
    }


@pytest.mark.project("paths")
def test_virtual_inputs_name_their_store_or_signature_and_key(fac: Fac) -> None:
    (record,) = _records(_load(fac, "--list", "--json", "count"))

    assert record["default"] is True
    assert record["inputs"] == [
        {"kind": "input", "store": "build/rows.txt", "key": "'a'"},
        {"kind": "input", "store": "Notes", "key": "'n'"},
        {"kind": "input", "fingerprint": "read_version", "key": "'version'"},
    ]


@pytest.mark.project("paths")
def test_virtual_outputs_name_their_id_store_and_key(fac: Fac) -> None:
    records = _records(_load(fac, "--list", "--json", "row", "note"))

    assert [(record["id"], record["outputs"]) for record in records] == [
        (
            "build/rows.txt[a]",
            [{"id": "build/rows.txt[a]", "store": "build/rows.txt", "key": "'a'"}],
        ),
        (
            "build/rows.txt[b]",
            [{"id": "build/rows.txt[b]", "store": "build/rows.txt", "key": "'b'"}],
        ),
        (
            "build/note.log",
            [{"path": "build/note.log"}, {"id": "note[n]", "store": "Notes", "key": "'n'"}],
        ),
    ]


@pytest.mark.project("paths")
def test_a_task_record_holds_its_docstring_and_inputs_and_no_outputs(fac: Fac) -> None:
    (record,) = _records(_load(fac, "--list", "--json", "deploy"))

    assert record == {
        "id": "deploy",
        "name": "deploy",
        "kind": "task",
        "doc": "Deploy the object.\n\nPrints where it went.",
        "default": False,
        "location": {"file": "fac.py", "line": 80, "column": 2},
        "inputs": [
            {"kind": "input", "path": "build/a.o"},
            {"kind": "input", "path": "src/a.c"},
        ],
        "outputs": [],
    }


@pytest.mark.project("paths")
def test_each_record_s_id_lists_exactly_that_record(fac: Fac) -> None:
    records = _records(_load(fac, "--list", "--json"))

    for record in records:
        assert _records(_load(fac, "--list", "--json", str(record["id"]))) == [record]


@pytest.mark.project("paths")
def test_targets_list_their_records_in_definition_order_each_once(fac: Fac) -> None:
    records = _records(_load(fac, "--list", "--json", "deploy", "compile", "build/a.o"))

    assert [record["id"] for record in records] == ["build/a.o", "deploy"]


@pytest.mark.project("paths")
def test_check_holds_why_each_rule_reached_is_stale_and_what_it_is_after(fac: Fac) -> None:
    document = _load(fac, "--check", "--json", "count")

    records = _records(document)
    assert all(record.keys() == {*RULE_KEYS, "stale", "after"} for record in records)
    assert [(record["id"], record["stale"], record["after"]) for record in records] == [
        ("build/rows.txt[a]", [{"reason": "first-run", "detail": ""}], []),
        ("build/note.log", [{"reason": "first-run", "detail": ""}], []),
        ("build/count.txt", [], ["build/rows.txt[a]", "build/note.log"]),
    ]


@pytest.mark.project("paths")
def test_check_names_a_current_rule_with_nothing_stale(root: Path, fac: Fac) -> None:
    fac("build/a.o")
    (root / "src" / "a.c").write_text("int edited;\n")

    records = _records(_load(fac, "--check", "--json", "build/a.o"))

    assert [(record["id"], record["stale"], record["after"]) for record in records] == [
        ("build/gen.h", [], []),
        ("build/a.o", [{"reason": "inputs", "detail": "src/a.c"}], []),
    ]


@pytest.mark.project("paths")
@pytest.mark.parametrize("args", [["--json"], ["--json", "--inputs", "compile"]])
def test_json_without_list_or_check_fails(fac: Fac, args: list[str]) -> None:
    result = fac(*args)

    assert result.status == 2
    assert result.out == ""

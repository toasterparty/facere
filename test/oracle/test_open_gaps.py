"""Hand reproductions of the staleness bugs the oracle found: each gap OPEN_GAPS names as a strict xfail, and each fixed one as a plain test."""

from pathlib import Path

from ..helpers import run_fac

_SEARCHING_PROJECT = """\
import os

import facere as fac


@fac.rule
def compile(source: fac.Input = "a.txt", target: fac.Output = fac.out("a.o")) -> None:
    for header in ("local/x.h", "include/x.h"):
        if os.path.isfile(header):
            fac.add_inputs([header])
            fac.write_text(target, fac.read_text(header))
            return


@fac.task
def add() -> None:
    os.makedirs("local", exist_ok=True)
    with open("local/x.h", "w", encoding="utf-8") as file:
        file.write("local")
"""


def test_a_header_a_task_adds_shadows_the_one_a_rule_after_the_task_found(tmp_path: Path) -> None:
    (tmp_path / "fac.py").write_text(_SEARCHING_PROJECT, encoding="utf-8")
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "include").mkdir()
    (tmp_path / "include" / "x.h").write_text("include", encoding="utf-8")
    assert run_fac(tmp_path).status == 0

    assert run_fac(tmp_path, "add", "build/a.o").status == 0

    assert (tmp_path / "build" / "a.o").read_text(encoding="utf-8") == "local"

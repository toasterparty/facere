"""The c-configurations example, compiled with zig through uvx."""

import shutil
import sys
from pathlib import Path

import pytest

from ..helpers import closing_line, copy_example, edit, run_fac


@pytest.mark.skipif(shutil.which("uvx") is None, reason="the example runs zig through uvx")
def test_a_configuration_rebuilds_apart_from_the_others(tmp_path: Path) -> None:
    root = copy_example("c-configurations", tmp_path)

    assert closing_line(root, "build/debug/src/main.o") == "Finished in <elapsed>. Executed 1 rule."
    assert closing_line(root) == "Finished in <elapsed>. Executed 5 rules. 1 output up to date."
    assert closing_line(root) == "Finished in <elapsed>. No work to do. 6 outputs up to date."
    assert closing_line(root, "release.app") == (
        "Finished in <elapsed>. No work to do. 3 outputs up to date."
    )

    edit(root / "fac.py", 'BUILD_NAME="release"', 'BUILD_NAME="shipping"')
    assert closing_line(root) == "Finished in <elapsed>. Executed 3 rules. 3 outputs up to date."

    ran = run_fac(root, "release.run")
    assert ran.out == "hello, world\nbuilt as shipping\n"
    assert run_fac(root, "debug.run").out == "hello, world\nbuilt as debug\n"
    assert run_fac(root, "run").out == (
        "hello, world\nbuilt as debug\nhello, world\nbuilt as shipping\n"
    )


@pytest.mark.skipif(shutil.which("uvx") is None, reason="the example runs zig through uvx")
def test_a_configurations_name_builds_its_program_and_a_pattern_builds_each(
    tmp_path: Path,
) -> None:
    root = copy_example("c-configurations", tmp_path)

    assert closing_line(root, "release") == "Finished in <elapsed>. Executed 3 rules."
    assert closing_line(root, "*.app") == (
        "Finished in <elapsed>. Executed 3 rules. 3 outputs up to date."
    )
    program_name = "app.exe" if sys.platform == "win32" else "app"
    assert sorted(path.parent.name for path in (root / "build").glob(f"*/{program_name}")) == [
        "debug",
        "release",
    ]

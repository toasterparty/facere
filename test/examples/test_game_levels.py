"""The game-levels example, which needs only Python."""

from pathlib import Path

from ..helpers import closing_line, copy_example, edit, run_fac

TABLE = """\
| Character | Tile |
| --- | --- |
| `#` | wall |
| `.` | floor |
| `~` | water |
| `$` | coin |
| `@` | start |
"""


def test_a_task_in_the_root_waits_on_a_rule_in_levels(tmp_path: Path) -> None:
    root = copy_example("game-levels", tmp_path)

    played = run_fac(root, "play")
    assert played.status == 0, played.err
    assert played.out == "cave: 8 x 5, 3 coins\nforest: 10 x 4, 2 coins\n"
    assert played.err == "Finished in <elapsed>. Executed 1 task and 1 rule.\n"

    assert closing_line(root, "levels.pack") == (
        "Finished in <elapsed>. No work to do. 1 output up to date."
    )

    (root / "levels" / "lake.txt").write_text("~$~\n~@$\n", encoding="utf-8")
    replayed = run_fac(root, "play")
    assert replayed.out == "cave: 8 x 5, 3 coins\nforest: 10 x 4, 2 coins\nlake: 3 x 2, 2 coins\n"
    assert replayed.err == "Finished in <elapsed>. Executed 1 task and 1 rule.\n"


def test_editing_the_excluded_tileset_executes_pack(tmp_path: Path) -> None:
    root = copy_example("game-levels", tmp_path)
    assert closing_line(root) == "Finished in <elapsed>. Executed 1 rule."

    edit(root / "vendor" / "tiles" / "tiles.txt", "$ coin\n", "$ gold\n")

    assert closing_line(root) == "Finished in <elapsed>. Executed 1 rule."
    assert run_fac(root, "play").out == "cave: 8 x 5, 0 coins\nforest: 10 x 4, 0 coins\n"


def test_the_vendored_tileset_builds_only_as_a_project_of_its_own(tmp_path: Path) -> None:
    root = copy_example("game-levels", tmp_path)
    tiles = root / "vendor" / "tiles"

    assert closing_line(tiles) == "Finished in <elapsed>. Executed 1 rule."
    assert (tiles / "build" / "tiles.md").read_text(encoding="utf-8") == TABLE
    assert closing_line(root) == "Finished in <elapsed>. Executed 1 rule."
    assert not (root / "build" / "tiles.md").exists()

    edit(root / "fac.py", 'fac.exclude("vendor")\n', "")
    included = run_fac(root)
    assert included.status == 2
    assert "rule 'vendor.tiles.table' (build/tiles.md) inputs tiles.txt" in included.err

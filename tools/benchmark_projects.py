"""Generate the projects the benchmarks time, each the shape of one of the requirements' 300 ms budgets, needing nothing but Python.

The root `fac.py` imports this module, and its rule writing each project declares this file as an input, so editing it regenerates every project.
"""

from collections.abc import Callable
from pathlib import Path

__all__ = ["PROJECTS", "generate"]

C_RULES = 1000
C_HEADERS = 5000
C_REPORTS = 30
STORE_RULES = 10000

# RULES compiles, each reading its own source and reporting REPORTS of HEADERS headers through
# fac.add_inputs, and one link over every object. No compiler is involved, so the times are
# Facere's own.
_C_FAC_PY = """\
import facere as fac

RULES = {rules}
HEADERS = {headers}
REPORTS = {reports}

COMPILES = [
    {{
        "source": f"src/s{{index:04d}}.c",
        "obj": fac.out(f"obj/s{{index:04d}}.o"),
        "headers": [f"include/h{{(index * 7 + step * 13) % HEADERS:04d}}.h" for step in range(REPORTS)],
    }}
    for index in range(RULES)
]


@fac.rule(each=COMPILES)
def compile_(source: fac.Input, obj: fac.Output, headers: list[str]):
    fac.add_inputs(headers)
    fac.write_text(obj, fac.read_text(source))


@fac.rule(default=True)
def link(objects: list[fac.Input] = [row["obj"] for row in COMPILES], app: fac.Output = fac.out("app")):
    fac.write_text(app, str(len(objects)))
"""

# RULES rules, each writing one virtual output, a line of a single file.
_STORE_FAC_PY = """\
import facere as fac

RULES = {rules}


class Rows(fac.FileStore):
    def read(self):
        rows = {{}}
        for line in fac.read_text(self.path).splitlines():
            row, _, text = line.partition(" ")
            rows[int(row)] = text
        return rows

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{{row}} {{text}}\\n" for row, text in rows.items()))


ROWS = Rows(fac.out("rows.txt"))
ROW_RULES = [{{"output": fac.Virtual(index, store=ROWS), "index": index}} for index in range(RULES)]


@fac.rule(each=ROW_RULES, default=True)
def row(output: fac.Output[fac.Virtual], index: int):
    fac.write(output, f"row {{index}}")
"""


def _generate_c(root: Path) -> None:
    (root / "src").mkdir(parents=True)
    (root / "include").mkdir()
    for index in range(C_HEADERS):
        (root / "include" / f"h{index:04d}.h").write_text(f"header {index}\n")
    for index in range(C_RULES):
        (root / "src" / f"s{index:04d}.c").write_text(f"source {index}\n")
    fac_py = _C_FAC_PY.format(rules=C_RULES, headers=C_HEADERS, reports=C_REPORTS)
    (root / "fac.py").write_text(fac_py)


def _generate_store(root: Path) -> None:
    root.mkdir(parents=True)
    (root / "fac.py").write_text(_STORE_FAC_PY.format(rules=STORE_RULES))


_GENERATORS: dict[str, Callable[[Path], None]] = {
    "c": _generate_c,
    "file-store": _generate_store,
}

# Each project's name, which is also its directory's.
PROJECTS = tuple(_GENERATORS)


def generate(project: str, directory: str) -> None:
    """Write the project named `project`, one of PROJECTS, into `directory`, which must not exist."""
    _GENERATORS[project](Path(directory))

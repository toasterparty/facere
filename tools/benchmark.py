#!/usr/bin/env python3
"""Time `fac` on the generated benchmark projects, using this tree's Facere.

Run it through the root `fac.py`, which generates each project as a directory output and passes the arguments after `--`: `fac bench` runs `time` on the C project, and `fac bench_report` runs `report` on every project. Each invocation timed is a fresh `python -m facere` process, run with -C into the project and --out under `out/` beside it, since the project is the root's directory output, and writing inside it would fail the root's damage check.

`time PROJECT` builds the project, then times RUNS no-op invocations and prints the median and the fastest. `--base REF` also times REF's `src/` with an output directory of its own, alternating the two trees run by run so drift in the machine's load hits both alike.

`report PROJECT...` builds each project, then runs RUNS no-op invocations with `--timings --json`, and prints per phase the build's time and the no-ops' median, then the no-ops' median and fastest totals. It fails where an invocation fails or a no-op executes anything, and never on a time.
"""

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

TOP_DIR = Path(__file__).resolve().parents[1]
TREE = "tree"
BASE = "base"
# The report's row for the whole invocation, a name no `--timings` phase takes.
TOTAL = "total"


class _Timings(NamedTuple):
    """One invocation's `--timings --json` report: milliseconds per phase and TOTAL, in Facere's order, and the ids of what it executed."""

    ms: dict[str, float]
    executed: tuple[str, ...]


def _calc_out_dir(project: Path, tree: str) -> Path:
    """Return the absolute output directory of `tree`'s invocations on `project`, since Facere reads a relative --out from the root."""
    return project.resolve().parent / "out" / project.name / tree


def _run_fac(
    project: Path, out: Path, src: Path | None = None, flags: tuple[str, ...] = ()
) -> tuple[float, str]:
    """Run one `fac` process on `project`, which must succeed, importing Facere from `src` where given, and return its seconds and its stderr."""
    env = os.environ if src is None else {**os.environ, "PYTHONPATH": str(src)}
    command = [sys.executable, "-m", "facere", "-q", "-C", str(project), "--out", str(out), *flags]
    start_s = time.perf_counter()
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
    elapsed_s = time.perf_counter() - start_s
    if result.returncode != 0:
        sys.exit(f"fac failed in {project}, status {result.returncode}:\n{result.stderr}")
    return elapsed_s, result.stderr


def _build(project: Path, out: Path, src: Path | None = None) -> float:
    """Build `project` from an empty output directory, and return the seconds it took."""
    shutil.rmtree(out, ignore_errors=True)
    elapsed_s, _ = _run_fac(project, out, src)
    return elapsed_s


def _export_src(ref: str, dest: Path) -> Path:
    archive = subprocess.run(
        ["git", "-C", str(TOP_DIR), "archive", ref, "src"], capture_output=True, check=False
    )
    if archive.returncode != 0:
        sys.exit(f"git archive {ref} failed:\n{archive.stderr.decode()}")
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)
    return dest / "src"


def _time(
    project: Path, trees: dict[str, tuple[Path, Path | None]], runs: int, settle_s: float
) -> None:
    """Build `project` into each tree's output directory with that tree's Facere, then time `runs` no-ops per tree, alternating trees run by run."""
    for label, (out, src) in trees.items():
        print(f"{label}: build {_build(project, out, src) * 1000:.0f} ms")
    time.sleep(settle_s)
    for out, src in trees.values():
        _run_fac(project, out, src)
    times_ms: dict[str, list[float]] = {label: [] for label in trees}
    for _ in range(runs):
        for label, (out, src) in trees.items():
            elapsed_s, _ = _run_fac(project, out, src)
            times_ms[label].append(elapsed_s * 1000)
    for label, runs_ms in times_ms.items():
        median_ms = statistics.median(runs_ms)
        print(f"{label}: no-op median {median_ms:.0f} ms, fastest {min(runs_ms):.0f} ms")


def _run_timings(project: Path, out: Path) -> _Timings:
    """Run one `fac --timings --json` on `project`, and return its report."""
    _, stderr = _run_fac(project, out, flags=("--timings", "--json"))
    lines = [line for line in stderr.splitlines() if line.startswith("{")]
    if len(lines) != 1:
        sys.exit(f"fac printed {len(lines)} JSON lines in {project}, not 1:\n{stderr}")
    report = json.loads(lines[0])
    return _Timings(
        ms={**report["phases_ms"], TOTAL: report["total_ms"]},
        executed=tuple(entry["id"] for entry in report["executed"]),
    )


def _format_report(project: Path, build: _Timings, noops: list[_Timings]) -> str:
    """Return a table of `build`'s phases beside the median of each over `noops`, then the no-ops' totals."""
    width = max(map(len, build.ms))
    lines = [
        f"{project.name}: a build, then the median of {len(noops)} no-ops, in ms",
        f"{'phase':<{width}}  {'build':>9}  {'no-op':>9}",
    ]
    for row, build_ms in build.ms.items():
        noop_ms = statistics.median(noop.ms[row] for noop in noops)
        lines.append(f"{row:<{width}}  {build_ms:>9.1f}  {noop_ms:>9.1f}")
    totals_ms = [noop.ms[TOTAL] for noop in noops]
    lines.append(
        f"no-op total: median {statistics.median(totals_ms):.1f} ms, fastest {min(totals_ms):.1f} ms"
    )
    return "\n".join(lines)


def _report(projects: list[Path], runs: int, settle_s: float) -> None:
    """Print, for each project, where a build and `runs` no-ops spend their time."""
    for project in projects:
        out = _calc_out_dir(project, TREE)
        shutil.rmtree(out, ignore_errors=True)
        build = _run_timings(project, out)
        time.sleep(settle_s)
        _run_fac(project, out)
        noops = [_run_timings(project, out) for _ in range(runs)]
        executed = sorted({id_ for noop in noops for id_ in noop.executed})
        if executed:
            sys.exit(f"a no-op of {project} executed {executed}")
        print(_format_report(project, build, noops), end="\n\n")


def main() -> None:
    settle = argparse.ArgumentParser(add_help=False)
    settle.add_argument(
        "--settle-s", type=float, default=2.5, help="wait after the build, so no entry is racy"
    )
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    time_parser = commands.add_parser("time", parents=[settle], help="time a project's no-op")
    time_parser.add_argument("project", type=Path)
    time_parser.add_argument("--runs", type=int, default=15)
    time_parser.add_argument(
        "--base", help="a git ref whose src/ to time against the working tree's"
    )
    report_parser = commands.add_parser(
        "report", parents=[settle], help="report where each project's time goes"
    )
    report_parser.add_argument("projects", type=Path, nargs="+")
    report_parser.add_argument("--runs", type=int, default=10)
    report_parser.add_argument(
        "--only", action="append", help="report only the project of this directory name"
    )
    args = parser.parse_args()
    if args.command == "report":
        names = [path.name for path in args.projects]
        unknown = set(args.only or ()) - set(names)
        if unknown:
            parser.error(f"--only names {sorted(unknown)}, none of the projects {names}")
        projects = [path for path in args.projects if args.only is None or path.name in args.only]
        _report(projects, args.runs, args.settle_s)
        return
    tree = (_calc_out_dir(args.project, TREE), None)
    if args.base is None:
        _time(args.project, {TREE: tree}, args.runs, args.settle_s)
        return
    with tempfile.TemporaryDirectory() as tmp:
        base = (_calc_out_dir(args.project, BASE), _export_src(args.base, Path(tmp)))
        _time(args.project, {TREE: tree, args.base: base}, args.runs, args.settle_s)


if __name__ == "__main__":
    main()

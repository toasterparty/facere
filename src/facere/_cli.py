"""The command line, `fac [TARGET...] [-- ARG...]`, also run in-process through fac.main."""

import argparse
import contextlib
import os
import sys
import time
from typing import TYPE_CHECKING

from facere import _build, _collect, _query
from facere._command import Commands
from facere._context import (
    FAC_PY_NAME,
    Context,
    activate,
    calc_state_path,
    normalize,
)
from facere._diagnostics import (
    Diagnostic,
    FacereError,
    Note,
    format_entering,
    format_leaving,
    format_line,
    format_path,
    print_error,
    print_warning,
)
from facere._load import enter_root
from facere._lock import LockTimeoutError, OutputLock
from facere._observed import Observed, calc_watch_key
from facere._output import Output, capture_recipes
from facere._signals import Signals, enable_interrupts, watch_signals
from facere._status import pin_status
from facere._summary import Outcome, Summary, format_summary
from facere._version import VERSION

if TYPE_CHECKING:
    from facere._timings import Timings

_HELP_EPILOG = """\
arguments after --:
  Facere parses nothing after --. Each ARG goes to every task among the
  targets that takes fac.Args, and at least one must when any ARG is given.

exit status:
  0    every target was built
  1    a recipe failed, or an output changed after its rule finished
  2    the build could not start: the command line, a fac.py, or a target is in error
  3    --lock-timeout ran out while another invocation held the output directory
  4    Facere itself raised, a bug, printed with its traceback
  130  the invocation was interrupted
  143  the invocation was asked to stop, as SIGTERM asks, and let the rules executing finish

Every invocation that parsed its arguments ends on a line starting with
Finished, Failed, Stopped, or Interrupted. With --watch, each build starts
with a line "fac: FILE modified" or "fac: N files modified", but for the
first, and ends with the line "fac: watching for changes".
"""
_AUTO = "auto"
# shutil.get_terminal_size's fallback, where no terminal or COLUMNS gives a width.
_DEFAULT_HELP_COLUMNS = 80


def main(args: list[str]) -> int:
    """Run the fac command line in-process with `args`, the arguments after the program name, and return its exit status."""
    return _main(args, None)


def console_main() -> int:
    # Imported here, since the package imports this module.
    import facere

    return _main(sys.argv[1:], facere._STARTED)


def _main(args: list[str], started: tuple[float, float] | None) -> int:
    """Run the command line on `args`, where `started`, for --timings, holds the `process_time` and `perf_counter` readings as the process began importing Facere, where the command line started the process, or None where fac.main was called in-process."""
    entry_s = time.perf_counter()
    parser = argparse.ArgumentParser(
        prog="fac",
        usage="%(prog)s [-h] [-C DIR] [--out DIR] [-j N] [-k] [--lock-timeout SECONDS] [-q] [-v] [--watch] [--list | --check | --inputs | --outputs] [--json] [--timings] [--version] [TARGET ...] [-- ARG ...]",
        description="Build each TARGET of the project that the fac.py files under the root define, in the order given.",
        epilog=_HELP_EPILOG,
        formatter_class=_build_help_formatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "targets",
        nargs="*",
        metavar="TARGET",
        help="a dotted rule or task name, as lib.test for test in lib/fac.py, which covers every rule of that name; a scope's name, which covers its rules, tasks, and scopes declared with default=True, or else every rule in it; a name in which * stands for any one part, as '*.release', quoted for the shell, which covers every name it matches; a fac.py's path, ::, and a name within that file, as 'my.lib/fac.py::x'; or, when it contains a path separator, one path a rule outputs, relative to the root, or a FileStore's path, which covers every rule writing to it. A TARGET ending in ] names one virtual output as messages show it, as in 'build/rows.txt[7]' or 'page[about]'. Without a TARGET, the root scope's defaults, or else every rule and no task. Consecutive targets that name no task are built together, and a task executes alone, once the targets before it are built",
    )
    parser.add_argument(
        "-C",
        dest="directory",
        metavar="DIR",
        help="run as if started in DIR, which becomes the root",
    )
    parser.add_argument(
        "--out",
        default="build",
        metavar="DIR",
        help="output directory, relative to the root and other than it (default: build)",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=_parse_jobs,
        default=None,
        metavar="N",
        help="how many rules may execute at once, or auto for every CPU Facere may use (default: auto)",
    )
    parser.add_argument(
        "-k",
        "--keep-going",
        action="store_true",
        help="after a failure, still build everything that does not depend on what failed",
    )
    parser.add_argument(
        "--lock-timeout",
        type=_parse_seconds,
        default=None,
        metavar="SECONDS",
        help="fail with status 3 instead of waiting longer than SECONDS for another invocation on the same output directory, where 0 fails at once (default: wait as long as it takes)",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="hide the output of every successful command not running live, as fac.Console.ON_FAILURE does",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="print each command, as one string, before it runs, and before each rule's commands, why it executes: first-run, code (its recipe or a module constant it reads), values (the parameters whose arguments changed, or env, epoch, or python), inputs, added-inputs (a file its recipe reported), outputs, or always, then what changed",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="build the targets, then build them again whenever a file the last build read, or a directory it listed, changes, until interrupted. A change during a build stops it as SIGTERM does, and every task among the targets restarts on each change",
    )
    queries = parser.add_mutually_exclusive_group()
    queries.add_argument(
        "--list",
        dest="query",
        action="store_const",
        const="--list",
        help="print each rule, task, and group the project defines, with the first line of its docstring, or, given TARGETs, what each resolves to, executing no recipe. -j, -k, -q, and -v change nothing here",
    )
    queries.add_argument(
        "--check",
        dest="query",
        action="store_const",
        const="--check",
        help="print each rule a build of the TARGETs would execute, as 'stale: RULE: REASON' with the reasons -v names, then each rule that may execute once those do, as 'after: RULE: after RULE, ...', executing no recipe and saving nothing but hashes. Exits 0 with stale rules, and 1 where an input is missing. -j, -k, -q, and -v change nothing here",
    )
    queries.add_argument(
        "--inputs",
        dest="query",
        action="store_const",
        const="--inputs",
        help="print the absolute path of every input of the TARGETs' rules and tasks, one per line, in target order, each once: those each declares, then those its rule's last execution reported, and a FileStore's path for its virtual inputs, executing no recipe",
    )
    queries.add_argument(
        "--outputs",
        dest="query",
        action="store_const",
        const="--outputs",
        help="print the absolute path of every output of the TARGETs' rules, one per line, in target order, each once, a FileStore's path standing for its virtual outputs, executing no recipe, so a script builds first, as in fac app && \"$(fac --outputs app)\"",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help='with --list or --check, print one JSON object instead of text, holding "root", the root\'s absolute path, "out", the output directory relative to it, and "records", one per rule and task, which a caller may parse, with the keys "Script against Facere" in the user docs\' Debugging page lists. With --timings, print its report as one line of JSON instead of text',
    )
    parser.add_argument(
        "--timings",
        action="store_true",
        help="before the closing line, print to stderr where the invocation's time went: its phases, from the interpreter's start to the state saved, each fac.py's execution with its slowest imports, each rule's and task's duration, and the critical path. Its layout may change in any release, JSON included",
    )
    # A cycle of a watch, which records in the state what it observed, for the watch to poll.
    parser.add_argument("--watched", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=VERSION)
    task_args = None
    if "--" in args:
        split = args.index("--")
        args, task_args = args[:split], tuple(args[split + 1 :])
    try:
        options = parser.parse_intermixed_args(args)
        if "" in (options.out, options.directory):
            parser.error("-C and --out take a directory, not an empty string")
        query = options.query
        if query is not None and options.watch:
            parser.error(f"{query} builds nothing, so it takes no --watch")
        if query is not None and bool(task_args):
            parser.error(f"{query} executes no task, so it takes no arguments after --")
        if options.json and query not in ("--list", "--check") and not options.timings:
            parser.error(
                "--json formats what --list, --check, or --timings prints, so it takes one of them"
            )
        if query in ("--inputs", "--outputs") and not options.targets:
            parser.error(f"{query} takes the targets whose {query[2:]} to print")
        if task_args is not None and not options.targets:
            parser.error("-- passes arguments to the tasks among the targets, which name none")
    except SystemExit as exit_:
        return exit_.code if isinstance(exit_.code, int) else 1
    if options.watch:
        return _watch(options, args, task_args)
    if options.watched:
        enable_interrupts()
    timings = None
    if options.timings:
        # Imported here, so an invocation without --timings pays nothing for it.
        from facere._timings import Timings

        timings = Timings(entry_s, started)
        timings.add("arguments", time.perf_counter() - entry_s)
    return _invoke(options, task_args, timings, is_process_start=started is not None)


def _build_help_formatter(prog: str) -> argparse.HelpFormatter:
    """Return a formatter wrapping to the width argparse's default would. argparse builds one for each argument it adds, and its default width imports shutil, which costs a no-op 4 ms."""
    return argparse.RawDescriptionHelpFormatter(prog, width=_calc_help_width())


def _calc_help_width() -> int:
    """Return the columns shutil.get_terminal_size gives, less the 2 argparse leaves as a margin."""
    try:
        columns = int(os.environ["COLUMNS"])
    except (KeyError, ValueError):
        columns = 0
    stdout = sys.__stdout__
    if columns <= 0 and stdout is not None:
        try:
            columns = os.get_terminal_size(stdout.fileno()).columns
        except (AttributeError, ValueError, OSError):
            columns = 0
    return (columns or _DEFAULT_HELP_COLUMNS) - 2


def _watch(options: argparse.Namespace, args: list[str], task_args: tuple[str, ...] | None) -> int:
    """Watch the targets, each cycle running fac --watched on `args`, the arguments before any `--`, less --watch, then `--` and `task_args`."""
    root = _resolve_root(options.directory) if options.directory is not None else os.getcwd()
    state_path = os.path.join(root, calc_state_path(normalize(options.out, root)))
    cycle_args = ["--watched", *(arg for arg in args if arg != "--watch")]
    if task_args is not None:
        cycle_args.extend(["--", *task_args])
    # Imported here, since it imports subprocess, which a build that runs no command never needs.
    from facere._watch import watch

    return watch(cycle_args, root, state_path, calc_watch_key(options.targets))


def _parse_jobs(text: str) -> int | None:
    if text == _AUTO:
        return None
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"takes a count of 1 or more, or {_AUTO}, not {text!r}")
    return int(text)


def _parse_seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        seconds = -1.0
    # Also rejects nan, which compares false.
    if not 0 <= seconds < float("inf"):
        raise argparse.ArgumentTypeError(f"takes a number of seconds, 0 or more, not {text!r}")
    return seconds


def _invoke(
    options: argparse.Namespace,
    task_args: tuple[str, ...] | None,
    timings: "Timings | None",
    *,
    is_process_start: bool,
) -> int:
    """Run the invocation the parsed `options` ask for, end it on the closing line, and return its exit status. Where `timings` is given, print where the time went before that line. `is_process_start` says whether the invocation started its process."""
    start_dir = os.getcwd()
    start_s = time.perf_counter()
    summary = Summary(is_query=options.query is not None)
    root = _resolve_root(options.directory) if options.directory is not None else start_dir
    if options.directory is not None:
        print(format_entering(root), file=sys.stderr)
    with watch_signals() as signals:
        outcome = _try_run(
            options, task_args, root, start_dir, summary, signals, timings, is_process_start
        )
    if summary.unsettled:
        print_warning(_merge(summary.unsettled, ", as for {} more rule{}"), start_dir)
    if summary.ended:
        note = _merge(summary.ended, ", and {} more recipe{}")
        print(format_line(note, "note", start_dir), file=sys.stderr)
    if timings is not None:
        report = [timings.format_json()] if options.json else timings.format_text()
        print("\n".join(report), file=sys.stderr)
    if options.directory is not None:
        print(format_leaving(root), file=sys.stderr)
    print(format_summary(summary, time.perf_counter() - start_s, outcome), file=sys.stderr)
    signals.end_if_hung_up()
    return outcome.value


def _merge(diagnostics: list[Diagnostic], more: str) -> Diagnostic:
    """Return the first of `diagnostics` counting the rest through `more`, so an invocation's own output stays within three lines."""
    first, *others = diagnostics
    if not others:
        return first
    counted = more.format(len(others), "" if len(others) == 1 else "s")
    return Diagnostic(first.location, first.message + counted)


def _try_run(
    options: argparse.Namespace,
    task_args: tuple[str, ...] | None,
    root: str,
    start_dir: str,
    summary: Summary,
    signals: Signals,
    timings: "Timings | None",
    is_process_start: bool,
) -> Outcome:
    """Run the invocation, printing whatever kept it from finishing, and return how it ended."""
    try:
        _run(options, task_args, root, start_dir, summary, signals, timings, is_process_start)
    except FacereError as error:
        print_error(error, start_dir)
        return Outcome.UNSTARTED
    except LockTimeoutError as error:
        print(f"fac: error: {error}", file=sys.stderr)
        return Outcome.LOCK_TIMEOUT
    except KeyboardInterrupt:
        return Outcome.INTERRUPTED
    except Exception:  # noqa: BLE001 - whatever Facere itself raises is reported as its bug
        import traceback

        traceback.print_exc()
        print("fac: error: Facere itself raised this, which is a bug in Facere", file=sys.stderr)
        return Outcome.CRASHED
    if summary.failed:
        return Outcome.FAILED
    return Outcome.STOPPED if signals.is_stop_requested else Outcome.FINISHED


def _run(
    options: argparse.Namespace,
    task_args: tuple[str, ...] | None,
    root: str,
    start_dir: str,
    summary: Summary,
    signals: Signals,
    timings: "Timings | None",
    is_process_start: bool,
) -> None:
    fac_py = os.path.join(root, FAC_PY_NAME)
    if not os.path.isfile(fac_py):
        raise FacereError(_build_missing_root_error(root, start_dir))
    out_dir = normalize(options.out, root)
    if out_dir == ".":
        message = "--out names the root, where outputs would mix with sources"
        raise FacereError(Diagnostic(None, message))
    if sys.flags.optimize:
        print(
            "fac: warning: Python runs with assertions disabled, so no recipe's assert checks anything",
            file=sys.stderr,
        )
    context = Context(
        root=root,
        out_dir=out_dir,
        fac_py=fac_py,
        is_quiet=options.quiet,
        is_verbose=options.verbose,
        has_terminal=_is_terminal(sys.stdin) and _is_terminal(sys.stderr),
        commands=Commands(),
        is_process_start=is_process_start,
        window_size=_try_fetch_window_size(),
        observed=Observed(options.targets) if options.watched else None,
        timings=timings,
    )
    lock = OutputLock(root, out_dir)

    def take_lock() -> None:
        if lock.is_held:
            return
        with context.timing("lock"):
            lock.take(
                options.lock_timeout,
                lambda line: print(f"fac: note: {line}", file=sys.stderr, flush=True),
            )

    with enter_root(context) as loader, activate(context):

        def collect() -> _collect.Project:
            with context.timing("validate"):
                return _collect.collect(context, loader)

        try:
            take_lock()
            project = collect()
            if options.query not in (None, "--check"):
                is_json = options.json and options.query == "--list"
                _print_query(context, project, options.query, options.targets, is_json)
                return
            with (
                pin_status(sys.stderr) as status_cb,
                capture_recipes(context) as (stdout, stderr),
            ):
                context.output = Output(stdout, stderr, status_cb)
                invocation = _build.Invocation(
                    context=context,
                    signals=signals,
                    summary=summary,
                    lock=lock,
                    start_dir=start_dir,
                    collect_cb=collect,
                    take_lock_cb=take_lock,
                    calc_jobs=lambda: options.jobs or _calc_default_jobs(),
                    keep_going=options.keep_going,
                    task_args=task_args,
                )
                if options.query is None:
                    _build.build(invocation, project, options.targets)
                    return
                checked = _build.check(invocation, project, options.targets)
            if options.json:
                print(_query.format_check_json(project, context.state_path, root, out_dir, checked))
                return
            for line in _query.format_check(checked):
                print(line)
        finally:
            if context.observed is not None and lock.is_held:
                with contextlib.suppress(OSError):
                    context.observed.save(context.state_path)
            lock.give()
            _collect.thaw(context)


def _print_query(
    context: Context, project: _collect.Project, query: str, targets: list[str], is_json: bool
) -> None:
    """Print what the query flag `query` asks of `targets`, as JSON where `is_json`. Raises FacereError for a target in error."""
    root = context.root
    if is_json:
        print(_query.format_list_json(project, context.state_path, root, context.out_dir, targets))
        return
    if query == "--inputs":
        lines = _query.list_inputs(project, context.state_path, root, targets)
    elif query == "--outputs":
        lines = _query.list_outputs(project, root, targets)
    elif targets:
        lines = _query.list_targets(project, root, targets)
    else:
        lines = _query.list_names(project)
    for line in lines:
        print(line)


def _calc_default_jobs() -> int:
    # Imported here, since a build that executes no more than one rule never asks.
    from facere._jobs import calc_default_jobs

    return calc_default_jobs()


def _is_terminal(stream: object) -> bool:
    try:
        return bool(stream.isatty())  # ty: ignore[missing-attribute]
    except (AttributeError, ValueError):
        return False


def _try_fetch_window_size() -> tuple[int, int] | None:
    """Return the rows and columns of the terminal Facere's stderr is, where a rule's command may get one like it, or None."""
    if sys.platform == "win32" or not _is_terminal(sys.stderr):
        return None
    try:
        size = os.get_terminal_size(sys.stderr.fileno())
    except (OSError, ValueError):
        return None
    return size.lines, size.columns


def _resolve_root(directory: str) -> str:
    """Return `directory` as `os.getcwd()` names it once inside, resolved except on Windows, so a path a recipe makes absolute compares with the root lexically."""
    if sys.platform == "win32":
        return os.path.abspath(directory)
    return os.path.realpath(directory)


def _build_missing_root_error(root: str, start_dir: str) -> Diagnostic:
    where = "the working directory" if root == start_dir else format_path(root, start_dir)
    message = f"no fac.py in {where}"
    ancestor = _find_ancestor_with_fac_py(root)
    if ancestor is None:
        return Diagnostic(None, message)
    relative = format_path(ancestor, start_dir)
    note = f"the nearest directory holding a fac.py is {relative}"
    return Diagnostic(None, message, (Note(None, note),))


def _find_ancestor_with_fac_py(directory: str) -> str | None:
    while True:
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent
        if os.path.isfile(os.path.join(directory, FAC_PY_NAME)):
            return directory

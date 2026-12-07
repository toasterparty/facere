"""Where one invocation's time went, for --timings: its phases on the main thread, each fac.py's load with its slowest imports, the hash cache's counts, each rule's and task's duration, and the critical path, formatted as text or as one line of JSON.

Only an invocation given --timings imports this module, so the timers elsewhere cost a check of `Context.timings` and nothing more.
"""

import builtins
import contextlib
import json
import sys
import threading
import time
import types
from collections.abc import Generator, Mapping, Sequence
from typing import Literal, NamedTuple, get_args

from facere._define import Definition
from facere._query import calc_id

Phase = Literal[
    "start",
    "import",
    "arguments",
    "enter",
    "lock",
    "walk",
    "load",
    "parse",
    "define",
    "validate",
    "fingerprint",
    "state",
    "records",
    "hash",
    "decide",
    "execute",
    "commit",
    "damage",
]
_REST = "rest"
# By phase, in the order the report lists them, `rest` last.
_DESCRIPTIONS: dict[str, str] = {
    "start": "interpreter start, as CPU time before Facere's first import",
    "import": "Facere's imports",
    "arguments": "parsing the command line",
    "enter": "entering the root: working directory, import path, and import caches",
    "lock": "taking the output directory's lock",
    "walk": "finding the fac.py files",
    "load": "executing the fac.py files",
    "parse": "parsing the project's own Python sources",
    "define": "defining rules and tasks from what the fac.py files declared",
    "validate": "validating names, inputs, and outputs, and building the graph",
    "fingerprint": "hashing syntax trees and values",
    "state": "reading the state",
    "records": "matching records to rules and giving the engine their traces",
    "hash": "stats and hashes on the main thread",
    "decide": "deciding which rules are stale",
    "execute": "waiting on the rules and tasks executing",
    "commit": "writing values to stores and saving the state",
    "damage": "checking that what was built was left intact",
    _REST: "everything else, freeing memory and printing included",
}
assert (*get_args(Phase), _REST) == tuple(_DESCRIPTIONS)
_MS_PER_S = 1000
_SHOWN_FAC_PYS = 10
_SHOWN_IMPORTS = 3
_KEPT_IMPORTS = 10
_SHOWN_EXECUTED = 10


class _Load(NamedTuple):
    """A fac.py's execution: its path relative to the root, its seconds, and each import it started that loaded a module, with its seconds, those nested in another left out."""

    relative: str
    seconds: float
    imports: list[tuple[str, float]]


class _Executed(NamedTuple):
    definition: Definition
    step: int
    start_s: float
    seconds: float


class Timings:
    """What an invocation's phases took, gathered while it runs.

    `entry_s` is the `perf_counter` reading as the command line was entered, and `started`, where the invocation is its process's first, the `process_time` and `perf_counter` readings as Facere's first import began. A phase is timed on the main thread, its time less that of the phases nested in it. Any thread may add a rule's or task's execution.
    """

    def __init__(self, entry_s: float, started: tuple[float, float] | None) -> None:
        self._origin_s = entry_s if started is None else started[1]
        self._phase_s = {phase: 0.0 for phase in _DESCRIPTIONS if phase != _REST}
        if started is None:
            del self._phase_s["start"], self._phase_s["import"]
        else:
            self._phase_s["start"] = started[0]
            self._phase_s["import"] = entry_s - started[1]
        # The seconds of the phases nested in each phase open on the main thread, innermost last.
        self._open: list[float] = []
        self._loads: list[_Load] = []
        self._paths = 0
        self._hashed = 0
        self._lock = threading.Lock()
        self._executed: list[_Executed] = []
        self._batch_start = 0
        self._critical: list[_Executed] = []

    def add(self, phase: Phase, seconds: float) -> None:
        """Count `seconds` the main thread spent in `phase` inside whichever phase is open."""
        self._phase_s[phase] += seconds
        if self._open:
            self._open[-1] += seconds

    @contextlib.contextmanager
    def timing(self, phase: Phase) -> Generator[None]:
        """Count the block, which runs on the main thread, as `phase`, less the phases nested in it."""
        self._open.append(0.0)
        start_s = time.perf_counter()
        try:
            yield
        finally:
            elapsed_s = time.perf_counter() - start_s
            self._phase_s[phase] += elapsed_s - self._open.pop()
            if self._open:
                self._open[-1] += elapsed_s

    @contextlib.contextmanager
    def loading(self, relative: str) -> Generator[None]:
        """Count the block, which executes the fac.py at `relative`, as `load`, noting each import it starts that loads a module."""
        imports: list[tuple[str, float]] = []
        original = builtins.__import__
        depth = 0

        def timed_import(
            name: str,
            globals: Mapping[str, object] | None = None,
            locals: Mapping[str, object] | None = None,
            fromlist: Sequence[str] | None = (),
            level: int = 0,
        ) -> types.ModuleType:
            nonlocal depth
            loaded = len(sys.modules)
            start_s = time.perf_counter()
            depth += 1
            try:
                return original(name, globals, locals, fromlist, level)
            finally:
                depth -= 1
                if not depth and len(sys.modules) != loaded:
                    imports.append(
                        (_format_import(name, fromlist, level), time.perf_counter() - start_s)
                    )

        start_s = time.perf_counter()
        # ty takes the module's function for a declared type, though the language lets a hook replace it.
        builtins.__import__ = timed_import  # ty: ignore[invalid-assignment]
        try:
            with self.timing("load"):
                yield
        finally:
            builtins.__import__ = original
            imports.sort(key=lambda item: -item[1])
            self._loads.append(
                _Load(relative, time.perf_counter() - start_s, imports[:_KEPT_IMPORTS])
            )

    def add_hash_counts(self, paths: int, hashed: int) -> None:
        """Count `paths` a hash cache looked at, and the `hashed` files it read."""
        with self._lock:
            self._paths += paths
            self._hashed += hashed

    @contextlib.contextmanager
    def executing(self, definition: Definition, step: int) -> Generator[None]:
        """Count the block, on any thread, as the execution of the recipe of `definition`, at `step` of the batch's graph."""
        start_s = time.perf_counter()
        try:
            yield
        finally:
            seconds = time.perf_counter() - start_s
            with self._lock:
                self._executed.append(_Executed(definition, step, start_s, seconds))

    def end_batch(self, upstream: Sequence[Sequence[int]]) -> None:
        """Extend the critical path by the longest chain, by duration, through the rules and tasks the batch executed, where `upstream` holds, per step of its graph, the steps it is ordered after."""
        with self._lock:
            executed = self._executed[self._batch_start :]
            self._batch_start = len(self._executed)
        self._critical.extend(_find_longest_chain(executed, upstream))

    def format_text(self) -> list[str]:
        """Return the lines of the report, as of now."""
        total_s, phase_s = self._calc_phases()
        lines = [f"fac: timings, {_format_ms(total_s)} in all:"]
        for phase, seconds in phase_s.items():
            detail = _DESCRIPTIONS[phase]
            if phase == "hash":
                paths = _format_count(self._paths, "path")
                files = _format_count(self._hashed, "file")
                detail += f"; on any thread, {paths} stat'd and {files} hashed in all"
            lines.append(f"  {_format_ms(seconds):>10}  {phase:<11}  {detail}")
            if phase == "load":
                lines.extend(self._format_loads())
        lines.extend(self._format_executed())
        lines.extend(self._format_critical())
        return lines

    def format_json(self) -> str:
        """Return the report as one line of JSON, as of now."""
        total_s, phase_s = self._calc_phases()
        report = {
            "total_ms": _to_ms(total_s),
            "phases_ms": {phase: _to_ms(seconds) for phase, seconds in phase_s.items()},
            "fac_pys": [
                {
                    "path": load.relative,
                    "ms": _to_ms(load.seconds),
                    "imports": [
                        {"import": text, "ms": _to_ms(seconds)} for text, seconds in load.imports
                    ],
                }
                for load in self._loads
            ],
            "hash_cache": {"paths": self._paths, "hashed": self._hashed},
            "executed": [
                {
                    "id": calc_id(executed.definition),
                    "kind": "task" if executed.definition.is_task else "rule",
                    "start_ms": _to_ms(executed.start_s - self._origin_s),
                    "ms": _to_ms(executed.seconds),
                }
                for executed in self._executed
            ],
            "critical_path": [calc_id(executed.definition) for executed in self._critical],
        }
        return json.dumps(report)

    def _calc_phases(self) -> tuple[float, dict[str, float]]:
        """Return the seconds since the invocation started, the interpreter's start included, and each phase's, the time no phase covers as `rest`."""
        total_s = time.perf_counter() - self._origin_s + self._phase_s.get("start", 0.0)
        phase_s = {**self._phase_s, _REST: total_s - sum(self._phase_s.values())}
        return total_s, phase_s

    def _format_loads(self) -> list[str]:
        loads = sorted(self._loads, key=lambda load: -load.seconds)
        lines = []
        for load in loads[:_SHOWN_FAC_PYS]:
            line = f"  {'':>10}  {_format_ms(load.seconds):>10}  {load.relative}"
            shown = [f"{text} {_format_ms(seconds)}" for text, seconds in load.imports]
            if shown:
                line += f", slowest imports: {'; '.join(shown[:_SHOWN_IMPORTS])}"
            lines.append(line)
        if len(loads) > _SHOWN_FAC_PYS:
            lines.append(f"  {'':>10}  and {len(loads) - _SHOWN_FAC_PYS} more fac.py files")
        return lines

    def _format_executed(self) -> list[str]:
        if not self._executed:
            return ["  executed: nothing"]
        executed = sorted(self._executed, key=lambda item: -item.seconds)
        lines = [f"  executed, {len(executed)} in all, slowest first:"]
        lines.extend(
            f"  {_format_ms(item.seconds):>10}  {item.definition.label}"
            for item in executed[:_SHOWN_EXECUTED]
        )
        if len(executed) > _SHOWN_EXECUTED:
            lines.append(f"  {'':>10}  and {len(executed) - _SHOWN_EXECUTED} more")
        return lines

    def _format_critical(self) -> list[str]:
        if not self._critical:
            return ["  critical path: nothing executed"]
        total_s = sum(item.seconds for item in self._critical)
        lines = [f"  critical path, {_format_ms(total_s)}, first to last:"]
        lines.extend(
            f"  {_format_ms(item.seconds):>10}  {item.definition.label}" for item in self._critical
        )
        return lines


def _find_longest_chain(
    executed: Sequence[_Executed], upstream: Sequence[Sequence[int]]
) -> list[_Executed]:
    """Return, first to last, the chain of `executed` along `upstream` whose durations sum the most, a step that did not execute weighing nothing but still ordering the steps around it."""
    by_step = {item.step: item for item in executed}
    # By step, the seconds of the longest chain ending there, and the step before it on that chain.
    longest: dict[int, tuple[float, int | None]] = {}
    for start in by_step:
        pending = [start]
        while pending:
            step = pending[-1]
            if step in longest:
                pending.pop()
                continue
            unknown = [other for other in upstream[step] if other not in longest]
            if unknown:
                pending.extend(unknown)
                continue
            pending.pop()
            before = max(upstream[step], key=lambda other: longest[other][0], default=None)
            before_s = 0.0 if before is None else longest[before][0]
            own_s = by_step[step].seconds if step in by_step else 0.0
            longest[step] = (before_s + own_s, before)
    if not longest:
        return []
    step: int | None = max(longest, key=lambda other: longest[other][0])
    chain = []
    while step is not None:
        if step in by_step:
            chain.append(by_step[step])
        step = longest[step][1]
    return chain[::-1]


def _format_import(name: str, fromlist: Sequence[str] | None, level: int) -> str:
    module = "." * level + name
    if fromlist is None or len(fromlist) == 0:
        return f"import {module}"
    return f"from {module} import {', '.join(fromlist)}"


def _format_count(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _to_ms(seconds: float) -> float:
    return round(seconds * _MS_PER_S, 3)


def _format_ms(seconds: float) -> str:
    return f"{seconds * _MS_PER_S:.1f} ms"

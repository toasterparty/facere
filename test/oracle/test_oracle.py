"""After any sequence of edits to a generated project, an incremental build leaves the outputs a build into a fresh output directory writes, executes exactly the rules the edits made stale, and leaves a second build nothing to execute.

Where an edit makes recipes fail, a build executes no rule downstream of a failure, executes every other stale rule with `-k` and only stale rules without, and leaves each rule it executed or found current with the outputs a fresh build writes. The build after a fix executes exactly the rules whose facts differ from their last success.

Where a recipe asks for a graceful stop, the rules executing finish and are recorded and nothing downstream starts. Where one interrupts, it stays unrecorded, and on one job so does nothing that had not finished. Either way the build after it executes exactly the rules still stale. Where a build names the task, each batch around it builds as an invocation of its own would, the edits the task makes included, and a failure, a stop, or an interrupt ends the invocation before the task and the targets after it.
"""

import collections
import copy
import enum
import os
import posixpath
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pytest
from hypothesis import HealthCheck, seed, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

import facere

from ..helpers import state_dir, wait_for_later_change_time
from .family import (
    ENVS,
    FAIL_TEXT,
    HALF_TEXT,
    LASTING_OUTPUTS,
    MANIFEST,
    MODULES,
    PARTS,
    SIGNAL_VARIABLE,
    SNAPSHOT,
    STAGED,
    TASK,
    TEXT_PATHS,
    TEXTS,
    VALUES,
    File,
    Project,
    Row,
    projects,
    subsets,
)

_OUT = "build"
_FRESH_OUT = "../fresh"
SETTINGS = settings(
    max_examples=6,
    stateful_step_count=8,
    deadline=None,
    database=None,
    suppress_health_check=list(HealthCheck),
)
_LONG_SETTINGS = settings(SETTINGS, max_examples=100, stateful_step_count=20, derandomize=False)
_LONG_SHARDS = 8
_MTIME_STEP_NS = 1_000_000_000
_SETTLED_CLOCK = SimpleNamespace(time_ns=lambda: time.time_ns() + 10_000_000_000)
"""A clock 10 s ahead, past the hash cache's racy margin, so every entry an invocation records under it is trusted."""
_PRINTED = ("ran ", "failed ", "task ")
"""How each line a recipe or the task prints starts."""


class _Refresh(enum.Enum):
    """A way to change what a stat shows of a file while keeping its content."""

    TOUCH = enum.auto()
    REWRITE = enum.auto()
    REPLACE = enum.auto()


class _Damage(enum.Enum):
    DELETE = enum.auto()
    OVERWRITE = enum.auto()


class _Signal(enum.Enum):
    STOP = enum.auto()
    INTERRUPT = enum.auto()


_SIGNAL_STATUSES = {_Signal.STOP: 143, _Signal.INTERRUPT: 130}


class _Arming(NamedTuple):
    """A signal the recipe of a row raises when the next build executes it, a build on one job where `is_serial`: the stale row at `position`, modulo their count, in that build's first batch."""

    signal: _Signal
    position: int
    is_serial: bool


class _Fired(NamedTuple):
    """A signal the recipe of the row `row_id` raises, in a build on one job where `is_serial`."""

    signal: _Signal
    row_id: str
    is_serial: bool


@dataclass(slots=True)
class _TaskPlan:
    """The next build's targets around TASK, rows before it by id and outputs after it, and the project as it stood before the edits since, which TASK applies.

    `removed_outputs` holds the outputs TASK deletes, as `remove_file` deletes the header a build left.
    """

    project: Project
    files: dict[str, File]
    before: tuple[str, ...]
    after: tuple[str, ...]
    removed_outputs: set[str] = field(default_factory=set)


class _Run(NamedTuple):
    """How an invocation exited, each line a recipe or the task printed, and its stderr."""

    status: int
    lines: list[str]
    err: str


class _Outcome(NamedTuple):
    """The ids of the rows whose recipe printed that it ran or failed, and each line printed more than once."""

    executed: set[str]
    failed: set[str]
    repeated: list[str]


class _Expected(NamedTuple):
    """What a batch reaching the rows `reached` must do: `first_failing` fail where it goes that far, `buildable` are each executed or found current, and `stale` maps those that must execute to why. `facts` holds what each buildable row depends on now, and `fresh` the outputs a fresh build writes."""

    reached: frozenset[str]
    first_failing: frozenset[str]
    buildable: list[str]
    facts: dict[str, dict[str, object]]
    stale: dict[str, list[str]]
    fresh: dict[str, File]


class _Record(NamedTuple):
    """What the row's rule depended on when a build last brought it up to date."""

    facts: dict[str, object]
    include_names: frozenset[str]


class _IncrementalBuilds(RuleBasedStateMachine):
    """Each rule edits the project or its outputs, or plans the next build, and the invariant then builds and checks.

    `records` mirrors what Facere's state should hold, so comparing a record with what its row depends on now names the rows a build must execute, and why. `uncertain` holds the rows an interrupt on several jobs may have left unrecorded, whose record holds what they depended on when they executed. `unbroken` holds the text each file held before `break_file` made it hold FAIL_TEXT.
    """

    def __init__(self, work: Path, capfd: pytest.CaptureFixture[str]) -> None:
        super().__init__()
        shutil.rmtree(work, ignore_errors=True)
        self.root = work / "project"
        self.fresh_dir = self.root / _FRESH_OUT
        self.capfd = capfd
        self.project: Project
        self.keeps_mtimes = False
        self.edits_per_build = 1
        self.builds_one_first = False
        self.keeps_going = False
        self.is_settled = False
        self.arming: _Arming | None = None
        self.plan: _TaskPlan | None = None
        self.unbroken: dict[str, str] = {}
        self.files: dict[str, File] = {}
        self.fresh: dict[str, File] | None = None
        self.records: dict[str, _Record] = {}
        self.uncertain: set[str] = set()
        self.damaged: set[str] = set()
        self.listing: frozenset[str] = frozenset()
        self.declared: frozenset[str] | None = None
        self.known_outputs: set[str] = set()
        self.unbuilt_edits = 0
        self.builds = 0
        self.log: list[str] = []
        self.helper_facts: dict[str, dict[str, object]] = {}

    @initialize(
        project=projects(),
        keeps_mtimes=st.booleans(),
        edits_per_build=st.integers(1, 2),
        builds_one_first=st.booleans(),
        keeps_going=st.booleans(),
    )
    def start(
        self,
        project: Project,
        keeps_mtimes: bool,
        edits_per_build: int,
        builds_one_first: bool,
        keeps_going: bool,
    ) -> None:
        """Write the project. With `keeps_mtimes`, each later edit restores its file's mtime, as `cp -p` and archive extraction do. A build follows every `edits_per_build` edits, with `builds_one_first` it builds one output before the rest, and with `keeps_going` it passes `-k`."""
        self.project = project
        self.helper_facts = project.calc_helper_facts()
        self.keeps_mtimes = keeps_mtimes
        self.edits_per_build = edits_per_build
        self.builds_one_first = builds_one_first
        self.keeps_going = keeps_going
        (self.root / "notes").mkdir(parents=True)
        self._apply("start")
        self.unbuilt_edits = edits_per_build

    @rule(path=st.sampled_from(TEXT_PATHS), text=st.sampled_from(TEXTS))
    def write_file(self, path: str, text: str) -> None:
        """Edit a source, a header, or a note, or add it."""
        self.project.write(path, text)
        self._apply(f"write {path} as {text!r}")

    @precondition(lambda self: self.project.find_removable())
    @rule(data=st.data())
    def remove_file(self, data: st.DataObject) -> None:
        """Remove a source, a note, or a header no include needs, a generated one included, deleting the header a build left, as for any output no rule declares anymore."""
        path = data.draw(st.sampled_from(self.project.find_removable()))
        self.project.remove(path)
        if self.plan is None:
            (self.root / _OUT / path).unlink(missing_ok=True)
        else:
            self.plan.removed_outputs.add(path)
        self._apply(f"remove {path}")

    @precondition(lambda self: self._find_breakable())
    @rule(data=st.data())
    def break_file(self, data: st.DataObject) -> None:
        """Make a source, a header, or a note hold FAIL_TEXT, which fails a recipe reading it."""
        breakable = self._find_breakable()
        path = data.draw(st.sampled_from(sorted(breakable)))
        self.unbroken[path] = breakable[path]
        self.project.write(path, FAIL_TEXT)
        self._apply(f"write {path} as {FAIL_TEXT!r}")

    @precondition(lambda self: self._find_broken())
    @rule()
    def fix_files(self) -> None:
        """Give each file still holding FAIL_TEXT back the text it held before, so a rule that never executed in between is current again."""
        broken = self._find_broken()
        for path, text in broken.items():
            self.project.write(path, text)
        self.unbroken.clear()
        self._apply(f"restore {sorted(broken)}")

    @precondition(lambda self: not self.is_settled)
    @rule()
    def let_files_settle(self) -> None:
        """Start every later invocation on a clock past the hash cache's racy margin, as after a pause, so the cache trusts a stat that matches its entry."""
        self.is_settled = True
        self._count_edit("pause until every file settles")

    @precondition(lambda self: self.arming is None and self.plan is None)
    @rule(data=st.data())
    def plan_next_build(self, data: st.DataObject) -> None:
        """Arm a signal in the recipe of a stale row of the next build, or have the next build name rows before TASK and lasting outputs after it, TASK applying every edit made from now until then, or both.

        A plan for TASK first writes a file, or breaks one, an edit the next build counts as made before it, so that the batch before TASK has a row to execute or one that fails.
        """
        # Hypothesis tries a rule with fewer arguments more often, so this one draws its own.
        signal = data.draw(st.sampled_from([_Signal.INTERRUPT, _Signal.STOP, None]))
        has_task = data.draw(st.booleans()) if signal is not None else True
        if signal is not None:
            position = data.draw(st.integers(0, 7))
            is_serial = data.draw(st.booleans())
            self.arming = _Arming(signal, position, is_serial)
            jobs = " on one job" if is_serial else ""
            self.log.append(f"arm a {signal.name.lower()} in stale row {position}{jobs}")
        if has_task:
            breakable = self._find_breakable()
            if breakable and data.draw(st.booleans()):
                path = data.draw(st.sampled_from(sorted(breakable)))
                self.unbroken[path] = breakable[path]
                text = FAIL_TEXT
            else:
                path = data.draw(st.sampled_from(TEXT_PATHS))
                text = data.draw(st.sampled_from(TEXTS))
            self.project.write(path, text)
            self._apply(f"write {path} as {text!r}", is_counted=False)
            rows = sorted(self.project.calc_rows())
            before = tuple(
                data.draw(st.lists(st.sampled_from(rows), min_size=1, max_size=2, unique=True))
            )
            after = data.draw(subsets(list(LASTING_OUTPUTS)))
            self.plan = _TaskPlan(copy.deepcopy(self.project), dict(self.files), before, after)
            self.log.append(f"build {list(before)}, {TASK}, then {list(after)}, {TASK} applying:")

    @rule(data=st.data())
    def include_headers(self, data: st.DataObject) -> None:
        name = data.draw(st.sampled_from(sorted(self.project.sources)))
        includes = data.draw(subsets(self.project.find_resolvable()))
        self.project.sources[name] = self.project.sources[name]._replace(includes=includes)
        self._apply(f"include {includes} from src/{name}.txt")

    @rule(data=st.data(), part=st.sampled_from(PARTS))
    def edit_code(self, data: st.DataObject, part: str) -> None:
        """Edit a recipe or a helper: what it returns, its syntax alone, its comments alone, or its name."""
        codes = self.project.find_codes()
        code = codes[data.draw(st.sampled_from(sorted(codes)))]
        setattr(code, part, getattr(code, part) + 1)
        self._apply(f"edit the {part} of {code.key}")

    @rule(data=st.data(), value=st.sampled_from(VALUES))
    def change_value(self, data: st.DataObject, value: object) -> None:
        """Change a constant, an argument, a default, or a closure variable, or generate a header."""
        setters = self.project.find_setters()
        name = data.draw(st.sampled_from(sorted(setters)))
        setters[name](value)
        self._apply(f"set {name} to {value!r}")

    @rule(module=st.sampled_from(MODULES))
    def comment_module(self, module: str) -> None:
        self.project.module_layouts[module] += 1
        self._apply(f"add a comment line to the top of {module}.py")

    @rule(env=st.sampled_from(ENVS))
    def change_env(self, env: dict[str, str | None]) -> None:
        self.project.env = env
        self._apply(f"call fac.env with {env}")

    @rule(is_swapped=st.booleans())
    def place_outputs(self, is_swapped: bool) -> None:
        self.project.is_swapped = is_swapped
        self._apply(f"declare the outputs of link {'swapped' if is_swapped else 'in order'}")

    @precondition(lambda _: sys.platform != "win32")
    @rule(data=st.data())
    def toggle_executable(self, data: st.DataObject) -> None:
        path = data.draw(st.sampled_from(sorted(self.files)))
        self.project.executables ^= {path}
        self._apply(f"toggle the executable bit of {path}")

    @rule(data=st.data(), how=st.sampled_from(_Refresh))
    def refresh_file(self, data: st.DataObject, how: _Refresh) -> None:
        """Change the timestamps or the inode of a project file or an output, and keep its content, so nothing is stale."""
        paths = [*self.files, *(f"{_OUT}/{output}" for output in self._find_outputs())]
        path = data.draw(st.sampled_from(sorted(paths)))
        if not (self.root / path).is_file():
            return
        self._refresh(self.root / path, how)
        self._count_edit(f"{how.name.lower()} {path}")

    @rule(data=st.data(), how=st.sampled_from(_Damage))
    def damage_output(self, data: st.DataObject, how: _Damage) -> None:
        outputs = self._find_outputs()
        output = data.draw(st.sampled_from(sorted(outputs)))
        if not (self.root / _OUT / output).is_file():
            return
        if how is _Damage.DELETE:
            (self.root / _OUT / output).unlink()
        else:
            (self.root / _OUT / output).write_bytes(b"damaged")
        self.damaged.add(outputs[output])
        self._count_edit(f"{how.name.lower()} {_OUT}/{output}")

    @precondition(lambda self: state_dir(self.root / _OUT).exists())
    @rule(is_state_alone=st.booleans())
    def delete_output_directory(self, is_state_alone: bool) -> None:
        """Delete the output directory, or Facere's state alone, which keeps the outputs and forgets every record."""
        directory = state_dir(self.root / _OUT) if is_state_alone else self.root / _OUT
        shutil.rmtree(directory)
        self.records.clear()
        self.listing = frozenset()
        self.declared = None
        self._count_edit(f"delete {directory.relative_to(self.root).as_posix()}")

    @invariant()
    def incremental_build_matches_a_fresh_build(self) -> None:
        if self.unbuilt_edits < self.edits_per_build:
            return
        arming, self.arming = self.arming, None
        plan, self.plan = self.plan, None
        self.builds += 1
        if plan is not None and self._build_around_task(plan, arming):
            arming = None
        rows = self.project.calc_rows()
        failing = self.project.find_failing()
        if self.builds_one_first and plan is None:
            self._build(rows, failing, sorted(rows)[self.builds % len(rows)])
        if self._build(rows, failing, None, arming):
            self._build(rows, failing, None)
        if failing:
            self._build(rows, failing, None)
        else:
            self._check_whole_build()
        if self.is_settled:
            marker = self.root.parent / "built"
            marker.write_bytes(b"")
            wait_for_later_change_time(marker)
        self.unbuilt_edits = 0

    def _check_whole_build(self) -> None:
        """Check that the output directory holds what a fresh build writes, orphans aside, and that a second build executes nothing."""
        fresh = self._build_fresh(self.project)
        built = _read_outputs(self.root / _OUT)
        orphans = self.known_outputs - fresh.keys()
        current = {path: file for path, file in built.items() if path not in orphans}
        assert current == fresh, self._describe("the incremental build differs from a fresh one")
        again = _parse_outcome(self._run_fac().lines).executed
        assert again == set(), self._describe(f"a second build executed {sorted(again)}")

    def _build(
        self,
        rows: dict[str, Row],
        failing: frozenset[str],
        row_id: str | None,
        arming: _Arming | None = None,
    ) -> bool:
        """Build the output of the row `row_id`, or every output when None, where the rows `failing` fail, and check what executed and what it wrote, and return whether `arming` raised its signal."""
        fresh = self._build_fresh(self.project)
        self._forget_records(rows, self.files)
        reached = set(rows) if row_id is None else {row_id, *rows[row_id].needs}
        expected = self._expect(rows, failing, reached, fresh)
        fired = _find_fired(arming, rows, expected, self.keeps_going)
        args = [
            *self._calc_options(fired),
            *([] if row_id is None else [f"{_OUT}/{rows[row_id].target}"]),
        ]
        run = self._run_fac(*args, status=None, armed=fired)
        command = " ".join(["fac", *args])
        outcome = _parse_outcome(run.lines)
        status = self._check_batch(rows, expected, outcome, command, self.root / _OUT, fired)
        assert run.status == status, self._describe(
            f"{command} exited with {run.status}, not {status}:\n{run.err}"
        )
        return fired is not None

    def _build_around_task(self, plan: _TaskPlan, arming: _Arming | None) -> bool:
        """Build the rows `plan` names before TASK, TASK, which applies the edits staged since the plan, and the outputs after it, in one invocation, check each batch as an invocation of its own, and return whether `arming` raised its signal, which it can only in the batch before TASK.

        The batch before TASK also builds what TASK inputs. TASK executes only where that batch may go on and every row it needs was executed or current, and where it never executes, the machine applies its edits once the build ends. The batch after it runs where the batch before may go on, from the project TASK left.
        """
        self._stage(plan)
        rows = plan.project.calc_rows()
        fresh = self._build_fresh(plan.project)
        self._forget_records(rows, plan.files)
        task_needs = plan.project.find_task_needs(rows)
        reached = {needed for row_id in plan.before for needed in (row_id, *rows[row_id].needs)}
        expected = self._expect(rows, plan.project.find_failing(), reached | task_needs, fresh)
        fired = _find_fired(arming, rows, expected, self.keeps_going)
        goes_on = fired is None and (self.keeps_going or not expected.first_failing)
        is_task_due = goes_on and task_needs <= set(expected.buildable)
        args = [
            *self._calc_options(fired),
            *(f"{_OUT}/{rows[row_id].target}" for row_id in plan.before),
            TASK,
            *(f"{_OUT}/{output}" for output in plan.after),
        ]
        command = " ".join(["fac", *args])
        run = self._run_fac(*args, status=None, armed=fired)
        lines = run.lines
        marker = f"task {TASK}"
        assert (marker in lines) == is_task_due, self._describe(
            f"in {command}, {TASK} {'executed' if marker in lines else 'never executed'}, where these failed or were stale: {sorted(expected.first_failing)} {expected.stale}"
        )
        if marker in lines:
            index = lines.index(marker)
            first, second = lines[:index], lines[index + 1 :]
        elif goes_on:
            # The batch before executes exactly its stale rows, so where nothing marks its end, its lines count it.
            index = len(expected.stale) + len(expected.first_failing)
            first, second = lines[:index], lines[index:]
        else:
            first, second = lines, []
        out_dir = self.root / SNAPSHOT if marker in lines else self.root / _OUT
        status = self._check_batch(rows, expected, _parse_outcome(first), command, out_dir, fired)
        if marker in lines:
            self.fresh = None
            project, files = self.project, self.files
        else:
            project, files = plan.project, plan.files
        if goes_on and plan.after:
            status = max(
                status, self._check_batch_after_task(project, files, plan, command, second)
            )
        else:
            assert not second, self._describe(
                f"{command} went on after its first batch, which ended it, to print {second}"
            )
        assert run.status == status, self._describe(
            f"{command} exited with {run.status}, not {status}:\n{run.err}"
        )
        if marker not in lines:
            _apply_manifest(self.root)
            self.fresh = None
        shutil.rmtree(self.root / STAGED)
        return fired is not None

    def _check_batch_after_task(
        self,
        project: Project,
        files: dict[str, File],
        plan: _TaskPlan,
        command: str,
        lines: list[str],
    ) -> int:
        """Check the batch building the outputs after TASK from `project`, which printed `lines`, and return the status it calls for."""
        rows = project.calc_rows()
        fresh = self._build_fresh(project)
        self._forget_records(rows, files)
        producers = {output: row_id for row_id, row in rows.items() for output in row.outputs}
        reached = {
            needed
            for output in plan.after
            for needed in (producers[output], *rows[producers[output]].needs)
        }
        expected = self._expect(rows, project.find_failing(), reached, fresh)
        return self._check_batch(
            rows, expected, _parse_outcome(lines), command, self.root / _OUT, None
        )

    def _expect(
        self,
        rows: dict[str, Row],
        failing: frozenset[str],
        reached: set[str],
        fresh: dict[str, File],
    ) -> _Expected:
        """Return what a batch reaching the rows `reached` must do, where the rows `failing` fail and `fresh` holds the outputs a fresh build writes.

        A row downstream of a failing one never executes, and each failing row not downstream of another fails with `-k`. Exactly the stale rows among the rest execute with `-k`, or where nothing reached fails, and some of them without, stopping at a failure.
        """
        first_failing = frozenset(
            reached_id
            for reached_id in failing.intersection(reached)
            if rows[reached_id].needs.isdisjoint(failing)
        )
        buildable = [
            reached_id
            for reached_id in sorted(reached)
            if reached_id not in failing and rows[reached_id].needs.isdisjoint(failing)
        ]
        facts = {
            reached_id: {
                **rows[reached_id].facts,
                **{f"built {path}": fresh[path] for path in rows[reached_id].built},
            }
            for reached_id in buildable
        }
        stale = {
            reached_id: reasons
            for reached_id in buildable
            if (reasons := self._find_stale_reasons(reached_id, facts[reached_id]))
        }
        return _Expected(frozenset(reached), first_failing, buildable, facts, stale, fresh)

    def _check_batch(
        self,
        rows: dict[str, Row],
        expected: _Expected,
        outcome: _Outcome,
        command: str,
        out_dir: Path,
        fired: _Fired | None,
    ) -> int:
        """Check what a batch executed against `expected`, and the bytes it left in `out_dir`, where `fired` raised its signal, update the records to match, and return the exit status the batch calls for."""
        stale = expected.stale.keys()
        extra = self.uncertain.intersection(expected.buildable)
        executed, failed = outcome.executed, outcome.failed
        assert not outcome.repeated, self._describe(f"{command} printed {outcome.repeated} twice")
        if fired is not None:
            self._check_signaled(rows, expected, outcome, command, fired)
        elif self.keeps_going or not expected.first_failing:
            assert failed == expected.first_failing, self._describe(
                f"in {command}, {sorted(failed)} failed, where these fail: {sorted(expected.first_failing)}"
            )
            assert stale <= executed <= stale | extra, self._describe(
                f"{command} executed {sorted(executed)}, where these were stale: {expected.stale}"
            )
        else:
            assert failed and failed <= expected.first_failing, self._describe(
                f"in {command}, {sorted(failed)} failed, where these fail: {sorted(expected.first_failing)}"
            )
            assert executed <= stale | extra, self._describe(
                f"{command} executed {sorted(executed)}, where these were stale: {expected.stale}"
            )
        fresh = expected.fresh
        built = _read_outputs(out_dir)
        current = [*executed, *(row_id for row_id in expected.buildable if row_id not in stale)]
        for current_id in current:
            self.records[current_id] = _Record(
                expected.facts[current_id], rows[current_id].include_names
            )
            for output in rows[current_id].outputs:
                assert built.get(output) == fresh[output], self._describe(
                    f"after {command}, {output} differs from a fresh build's"
                )
        ended = {fired.row_id} if fired is not None and fired.signal is _Signal.INTERRUPT else set()
        for ended_id in failed | ended:
            self.records.pop(ended_id, None)
            if ended_id in failed and not self.project.leaves_half:
                continue
            for output in rows[ended_id].outputs:
                content = built[output].content if output in built else None
                assert content == HALF_TEXT.encode(), self._describe(
                    f"after {command}, {output} holds {content!r}, not what its recipe left"
                )
        # On several jobs, a rule may finish after the interrupt, which leaves it unrecorded.
        is_uncertain = fired is not None and bool(ended) and not fired.is_serial
        self.uncertain = set(executed) if is_uncertain else set()
        self.damaged.difference_update(executed)
        return _calc_status(fired, has_failed=bool(failed))

    def _check_signaled(
        self,
        rows: dict[str, Row],
        expected: _Expected,
        outcome: _Outcome,
        command: str,
        fired: _Fired,
    ) -> None:
        """Check that a stop let the row raising it finish and started nothing downstream, and that an interrupt executed only stale rows besides the one raising it. A stop may come before some failing rows start."""
        stale = expected.stale.keys()
        extra = self.uncertain.intersection(expected.buildable)
        executed = outcome.executed
        assert outcome.failed <= expected.first_failing, self._describe(
            f"in {command}, {sorted(outcome.failed)} failed, where these fail: {sorted(expected.first_failing)}"
        )
        assert executed <= stale | extra, self._describe(
            f"{command} executed {sorted(executed)}, where these were stale: {expected.stale}"
        )
        if fired.signal is _Signal.INTERRUPT:
            assert fired.row_id not in executed, self._describe(
                f"{command} finished {fired.row_id}, which its interrupt ended"
            )
            return
        late = sorted(row_id for row_id in executed if fired.row_id in rows[row_id].needs)
        assert fired.row_id in executed and not late, self._describe(
            f"{command} executed {sorted(executed)}, where {fired.row_id} asked for a stop"
        )

    def _calc_options(self, fired: _Fired | None) -> list[str]:
        return [
            *(["-k"] if self.keeps_going else []),
            *(["-j", "1"] if fired is not None and fired.is_serial else []),
        ]

    def _stage(self, plan: _TaskPlan) -> None:
        """Write each file the edits since `plan` changed under STAGED, and MANIFEST, for TASK to apply, and delete SNAPSHOT."""
        staged_dir = self.root / STAGED
        shutil.rmtree(staged_dir, ignore_errors=True)
        shutil.rmtree(self.root / SNAPSHOT, ignore_errors=True)
        staged_dir.mkdir()
        edits = []
        for index, (path, file) in enumerate(sorted(self.files.items())):
            if plan.files.get(path) == file:
                continue
            self._write(staged_dir / str(index), file, self.root / path)
            edits.append(f"{index}\t{path}")
        edits += [f"-\t{path}" for path in sorted(plan.files.keys() - self.files.keys())]
        edits += [f"-\t{_OUT}/{output}" for output in sorted(plan.removed_outputs)]
        (self.root / MANIFEST).write_text("".join(f"{edit}\n" for edit in edits), encoding="utf-8")

    def _forget_records(self, rows: dict[str, Row], files: dict[str, File]) -> None:
        """Forget what an invocation forgets before it builds: the record of each rule no longer declared, and of each whose recipe reported a file name that one of `files` or an output new since the last invocation has."""
        listing = frozenset(path for path in files if not path.startswith("../"))
        declared = frozenset(output for row in rows.values() for output in row.outputs)
        new = (listing - self.listing) | (declared - (self.declared or declared))
        new_names = {posixpath.basename(path) for path in new}
        self.records = {
            row_id: record
            for row_id, record in self.records.items()
            if row_id in rows and record.include_names.isdisjoint(new_names)
        }
        self.listing = listing
        self.declared = declared

    def _find_stale_reasons(self, row_id: str, facts: dict[str, object]) -> list[str]:
        record = self.records.get(row_id)
        if record is None:
            return ["no record"]
        changed = [
            key
            for key in sorted(facts.keys() | record.facts.keys())
            if facts.get(key) != record.facts.get(key)
        ]
        return [*changed, *(["damaged output"] if row_id in self.damaged else [])]

    def _build_fresh(self, project: Project) -> dict[str, File]:
        """Return the outputs a build into a fresh output directory writes from `project`, which must be on disk, checking it wrote every output no failure blocks.

        Where a recipe fails, it passes `-k` on one job, so that stopping at the first failure would leave out the rules not yet started.
        """
        if self.fresh is None:
            shutil.rmtree(self.fresh_dir, ignore_errors=True)
            failing = project.find_failing()
            args = ["-k", "-j", "1"] if failing else []
            args += ["--out", _FRESH_OUT]
            self._run_fac(*args, status=1 if failing else 0)
            self.fresh = _read_outputs(self.fresh_dir)
            self.known_outputs.update(self.fresh)
            missing = [
                output
                for row_id, row in project.calc_rows().items()
                if row_id not in failing and row.needs.isdisjoint(failing)
                for output in row.outputs
                if output not in self.fresh
            ]
            assert not missing, self._describe(
                f"{' '.join(['fac', *args])} left out {missing}, which no failure blocks"
            )
        return self.fresh

    def _run_fac(self, *args: str, status: int | None = 0, armed: _Fired | None = None) -> _Run:
        """Run fac in the project, which must exit with `status` unless None, on the settled clock once `let_files_settle` ran, with `armed` raising its signal."""
        self.capfd.readouterr()
        with pytest.MonkeyPatch.context() as patch:
            if self.is_settled:
                patch.setattr("facere._cache.time", _SETTLED_CLOCK)
            if armed is not None:
                printed = armed.row_id if "/" not in armed.row_id else f"{_OUT}/{armed.row_id}"
                patch.setenv(SIGNAL_VARIABLE, f"{armed.signal.name.lower()} {printed}")
            actual = facere.main(["-C", str(self.root), *args])
        captured = self.capfd.readouterr()
        assert status is None or actual == status, self._describe(
            f"{' '.join(['fac', *args])} exited with {actual}, not {status}:\n{captured.err}"
        )
        lines = [line for line in captured.out.splitlines() if line.startswith(_PRINTED)]
        return _Run(actual, lines, captured.err)

    def _apply(self, edit: str, *, is_counted: bool = True) -> None:
        """Write the files the project now renders to, where they differ from those on disk, or while a plan stands, leave them for TASK to apply, raising the epoch first where the edit changed what a helper adds to an output, as a person editing a helper would. Only an edit `is_counted` brings the next build closer."""
        helper_facts = self.project.calc_helper_facts()
        if helper_facts != self.helper_facts:
            self.helper_facts = helper_facts
            self.project.epoch += 1
            edit = f"{edit}, raising the epoch to {self.project.epoch}"
        files = self.project.render()
        if files == self.files:
            return
        if self.plan is None:
            self._write_changes(self.files, files)
            self.fresh = None
        self.files = files
        if is_counted:
            self._count_edit(edit)
        else:
            self.log.append(edit)

    def _write_changes(self, before: dict[str, File], after: dict[str, File]) -> None:
        """Make the project on disk, which holds the files `before`, hold the files `after`."""
        for path in before.keys() - after.keys():
            (self.root / path).unlink()
        for path, file in after.items():
            if before.get(path) != file:
                self._write(self.root / path, file, self.root / path)

    def _write(self, path: Path, file: File, replaced: Path) -> None:
        """Write `file` to `path`, which replaces `replaced`, keeping the mtime of `replaced` with `keeps_mtimes`."""
        before = replaced.stat() if self.keeps_mtimes and replaced.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(file.content)
        path.chmod(0o755 if file.is_executable else 0o644)
        if before is not None:
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    def _refresh(self, path: Path, how: _Refresh) -> None:
        match how:
            case _Refresh.TOUCH:
                before = path.stat()
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + _MTIME_STEP_NS))
            case _Refresh.REWRITE:
                path.write_bytes(path.read_bytes())
            case _Refresh.REPLACE:
                replacement = path.with_name(f"{path.name}.copy")
                shutil.copy(path, replacement)
                os.replace(replacement, path)

    def _find_breakable(self) -> dict[str, str]:
        return {path: text for path, text in self.project.find_texts().items() if text != FAIL_TEXT}

    def _find_broken(self) -> dict[str, str]:
        """Return the text each file still holding FAIL_TEXT held before `break_file`, by its path."""
        texts = self.project.find_texts()
        return {path: text for path, text in self.unbroken.items() if texts.get(path) == FAIL_TEXT}

    def _count_edit(self, edit: str) -> None:
        self.log.append(edit)
        self.unbuilt_edits += 1

    def _find_outputs(self) -> dict[str, str]:
        """Return the id of the row of each declared output, by the output's path. Which of them a build without `-k` wrote depends on the schedule, so the outputs on disk must not decide what Hypothesis draws."""
        return {
            output: row_id
            for row_id, row in self.project.calc_rows().items()
            for output in row.outputs
        }

    def _describe(self, failure: str) -> str:
        edits = "\n".join(f"    {edit}" for edit in self.log)
        return f"{failure}\nproject: {self.root}\nedits:\n{edits}"


def _find_fired(
    arming: _Arming | None, rows: dict[str, Row], expected: _Expected, keeps_going: bool
) -> _Fired | None:
    """Return the signal `arming` raises in a batch `expected` describes, where a row is stale and no failure can end the batch first.

    Only a stop with `-k` shares a batch with failures: a recipe failing after an interrupt is never reported, so whether it lost its record is up to the schedule. Rows needing fewer come first, so a low position arms a row that others not downstream of it may follow.
    """
    if arming is None or not expected.stale:
        return None
    if expected.first_failing and not (keeps_going and arming.signal is _Signal.STOP):
        return None
    stale = sorted(expected.stale, key=lambda row_id: (len(rows[row_id].needs), row_id))
    return _Fired(arming.signal, stale[arming.position % len(stale)], arming.is_serial)


def _calc_status(fired: _Fired | None, *, has_failed: bool) -> int:
    """Return the exit status of a batch where `fired` raised its signal, which a failure overrides unless it interrupted."""
    if fired is not None and fired.signal is _Signal.INTERRUPT:
        return _SIGNAL_STATUSES[fired.signal]
    if has_failed:
        return 1
    return 0 if fired is None else _SIGNAL_STATUSES[fired.signal]


def _apply_manifest(root: Path) -> None:
    """Apply MANIFEST, as TASK would have."""
    for line in (root / MANIFEST).read_text(encoding="utf-8").splitlines():
        staged, path = line.split("\t")
        if staged == "-":
            (root / path).unlink(missing_ok=True)
            continue
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        os.replace(root / STAGED / staged, root / path)


def _parse_outcome(lines: list[str]) -> _Outcome:
    counts = collections.Counter(lines)
    return _Outcome(
        _find_row_ids(lines, "ran "),
        _find_row_ids(lines, "failed "),
        sorted(line for line, count in counts.items() if count > 1),
    )


def _find_row_ids(lines: list[str], prefix: str) -> set[str]:
    return {
        line.removeprefix(prefix).removeprefix(f"{_OUT}/")
        for line in lines
        if line.startswith(prefix)
    }


def _read_outputs(out_dir: Path) -> dict[str, File]:
    """Return every file under `out_dir` by its path relative to it, Facere's state aside."""
    return {
        path.relative_to(out_dir).as_posix(): File(path.read_bytes(), os.access(path, os.X_OK))
        for path in sorted(out_dir.rglob("*"))
        if path.is_file() and not path.is_relative_to(state_dir(out_dir))
    }


def run_machine(
    work: Path,
    capfd: pytest.CaptureFixture[str],
    machine_settings: settings,
    fixed_seed: int | None,
) -> None:
    """Run the state machine in `work`, under `fixed_seed`, or under a new seed on every run when None."""

    class Machine(_IncrementalBuilds):
        def __init__(self) -> None:
            super().__init__(work, capfd)

    factory = Machine if fixed_seed is None else seed(fixed_seed)(Machine)
    run_state_machine_as_test(factory, settings=machine_settings)


def test_incremental_build_matches_a_fresh_build_after_any_edits(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    run_machine(tmp_path / "example", capfd, SETTINGS, fixed_seed=0)


@pytest.mark.long
@pytest.mark.parametrize("shard", range(_LONG_SHARDS))
def test_incremental_build_matches_a_fresh_build_over_a_long_run(
    shard: int, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """Each shard explores under a new seed on every run, and a failure prints the seed that repeats it."""
    run_machine(tmp_path / "example", capfd, _LONG_SETTINGS, fixed_seed=None)

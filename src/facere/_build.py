"""Building targets: answering the dependency engine, which decides which rules are stale and in what order, by hashing files and executing recipes on worker threads.

The main thread executes no recipe. It answers the engine until the first rule is stale, then waits on the workers, since only it receives the signals that end a build early.
"""

import contextlib
import enum
import os
import posixpath
import threading
import time
from collections.abc import Callable, Iterable
from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING, Literal, NamedTuple

from facere import _state
from facere._audit import ensure_audit_hook
from facere._cache import HashCache, Hashed, Look, Snapshot
from facere._collect import Project
from facere._command import format_command_failure
from facere._context import (
    Console,
    Context,
    Recipe,
    calc_path_key,
    iter_self_and_parents,
    normalize,
)
from facere._define import Definition
from facere._diagnostics import (
    Diagnostic,
    FacereError,
    Note,
    format_error,
    format_exception,
)
from facere._engine import (
    Built,
    Engine,
    Failed,
    Missing,
    NeedDigests,
    Pause,
    Reason,
    Run,
    Status,
    Trace,
    Verdict,
)
from facere._fingerprint import find_changed_values
from facere._hash import iter_strings
from facere._load import ensure_listings
from facere._lock import OutputLock
from facere._observed import Observed
from facere._output import Chunk, Output
from facere._reasons import Explanation, explain, format_explanation
from facere._schedule import Crew
from facere._signals import Signals
from facere._stores import Signatures, StoreBatch, StoreError
from facere._summary import Summary
from facere._targets import Target, plan, resolve, resolve_all, take_batch, validate_task_args

if TYPE_CHECKING:
    from facere._timings import Timings

# How long an interrupt waits for the recipes whose commands it killed, before the invocation ends without them.
_INTERRUPT_GRACE_S = 1.0
# How long a stopped task's commands get to end by themselves before they are killed.
_STOP_GRACE_S = 10.0
_NOTHING_UNRECORDED = _state.Unrecorded((), None)


class _Damage(enum.StrEnum):
    """How an output this invocation built differs from how its rule left it."""

    CHANGED = enum.auto()
    VANISHED = enum.auto()


class _RecipeFailure(Exception):
    """A rule or task failed. `output` holds what its recipe wrote before it did."""

    def __init__(
        self,
        definition: Definition,
        *,
        error: BaseException | None = None,
        reason: str = "",
        notes: tuple[Note, ...] = (),
        output: Iterable[Chunk] = (),
    ) -> None:
        super().__init__(definition.label)
        self.definition = definition
        self.error = error
        self.reason = reason
        self.notes = notes
        self.output = tuple(output)


class _EndedError(Exception):
    """An interrupt or a stop ended a recipe before it finished."""


# Plain classes with slots, since defining a dataclass or a named tuple costs every invocation
# 0.1 to 0.6 ms at import.
class Invocation:
    """What the command line gives a build, and what the build's batches share.

    `collect_cb` loads the project again, `take_lock_cb` takes the output directory's lock unless it is held, and `calc_jobs` returns how many recipes may execute at once. `reached` counts the rules and tasks reached so far, and `built` holds each output and virtual output this invocation built, by engine key, with its rule and the digest it left.
    """

    __slots__ = (
        "built",
        "calc_jobs",
        "collect_cb",
        "context",
        "keep_going",
        "lock",
        "reached",
        "signals",
        "signatures",
        "start_dir",
        "summary",
        "take_lock_cb",
        "task_args",
    )

    def __init__(
        self,
        *,
        context: Context,
        signals: Signals,
        summary: Summary,
        lock: OutputLock,
        start_dir: str,
        collect_cb: Callable[[], Project],
        take_lock_cb: Callable[[], None],
        calc_jobs: Callable[[], int],
        keep_going: bool,
        task_args: tuple[str, ...] | None,
    ) -> None:
        self.context = context
        self.signals = signals
        self.summary = summary
        self.lock = lock
        self.start_dir = start_dir
        self.collect_cb = collect_cb
        self.take_lock_cb = take_lock_cb
        self.calc_jobs = calc_jobs
        self.keep_going = keep_going
        self.task_args = task_args
        self.reached = 0
        self.built: dict[str, tuple[Definition, str]] = {}
        self.signatures = Signatures()

    @property
    def output(self) -> Output:
        """Facere's own streams, which the context holds while a build runs."""
        assert self.context.output is not None
        return self.context.output


def build(invocation: Invocation, project: Project, targets: list[str]) -> None:
    """Build `targets` in order, or when it is empty the defaults, else every rule: each run of rules among them together, then the task that follows them, loading the project again after each task that more targets follow.

    A failure is printed as it happens and counted in the summary. Raises FacereError where a target or the arguments after `--` are in error, before anything executes, and KeyboardInterrupt on an interrupt, once every running command is killed.
    """
    context = invocation.context
    pending = plan(project, context.root, targets)
    resolved = [found for target in pending for found in resolve(project, context.root, target)]
    validate_task_args(resolved, invocation.task_args)
    ensure_audit_hook()
    while True:
        rules, task, pending = take_batch(project, context.root, pending)
        with context.timing("decide"):
            with context.timing("records"):
                builder = _Builder(invocation, project)
            can_continue = builder.build(rules, task, pending)
        if not (pending and can_continue):
            break
        invocation.take_lock_cb()
        project = invocation.collect_cb()
    if can_continue and not invocation.summary.failed and invocation.lock.is_held:
        with context.timing("damage"):
            builder.validate_built_intact()


class Checked(NamedTuple):
    """What a check found, each rule in definition order: `reached`, every rule the targets reach; `stale`, why each stale rule would execute; and `after`, for each rule left unchecked, the rules upstream whose check left it so, which a build executes, or fails for a missing input, first."""

    reached: list[Definition]
    stale: dict[Definition, Explanation]
    after: dict[Definition, list[Definition]]


def check(invocation: Invocation, project: Project, targets: list[str]) -> Checked:
    """Decide which rules a build of `targets` would execute and why, executing no recipe, and saving nothing of the state but the hash cache. A task among them reaches the rules it inputs. A rule whose input is missing is printed and counted as failed, as a build does. Raises FacereError where a target is in error."""
    definitions = resolve_all(project, invocation.context.root, targets)
    context = invocation.context
    with context.timing("decide"):
        with context.timing("records"):
            builder = _Builder(invocation, project, is_dry=True)
        checked = builder.check(definitions)
    invocation.summary.stale = len(checked.stale)
    return checked


def _format_failure(failure: _RecipeFailure, start_dir: str) -> list[Chunk]:
    """Return what a failure prints: what its recipe wrote, the failing command or exception, then the line naming the rule or task."""
    chunks: list[Chunk] = list(failure.output)
    error = failure.error
    if error is not None:
        command_failure = format_command_failure(error)
        if command_failure is not None:
            chunks.extend(command_failure)
        else:
            chunks.append((True, format_exception(error)))
    message = f"{failure.definition.label} failed" + (
        f": {failure.reason}" if failure.reason else ""
    )
    located = FacereError(Diagnostic(failure.definition.location, message, failure.notes))
    chunks.append((True, "".join(f"{line}\n" for line in format_error(located, start_dir))))
    return chunks


def _format_store_failure(failure: StoreError, start_dir: str) -> list[Chunk]:
    """Return what a store's failure prints: the exception its method raised, if any, then the line naming the store, the method, and what happened."""
    chunks: list[Chunk] = []
    if failure.error is not None:
        chunks.append((True, format_exception(failure.error)))
    store = failure.store
    message = f"store {store.name} failed: its {failure.method} {failure.reason}"
    located = FacereError(Diagnostic(store.location, message))
    chunks.append((True, "".join(f"{line}\n" for line in format_error(located, start_dir))))
    return chunks


def _calc_damage(current: str | None, digest: str) -> _Damage | None:
    """Return how an output whose digest is now `current`, None where it is gone, differs from the content with digest `digest` that its rule left, or None where it doesn't."""
    if current is None:
        return _Damage.VANISHED
    return _Damage.CHANGED if current != digest else None


def _find_new_shadowed(
    context: Context,
    records: dict[tuple[str, ...], _state.Record],
    saved_listing: frozenset[str],
    new_outputs: frozenset[str],
) -> tuple[dict[tuple[str, ...], str], frozenset[str] | None]:
    """Return, by the key of each of `records` that names a file name a file new since the last invocation has, or an output no rule declared then, that new path, whether or not this invocation's targets reach its rule, with the tree's listing where it differs from `saved_listing`, else None."""
    if not _state.has_added_names(records):
        return {}, None
    listing = frozenset(ensure_listings(context).iter_files(context.out_dir))
    if listing == saved_listing and not new_outputs:
        return {}, None
    shadowed = _find_shadowed(records, (listing - saved_listing) | new_outputs)
    return shadowed, None if listing == saved_listing else listing


def _map_names(paths: Iterable[str]) -> dict[str, str]:
    """Return, by the path key of each file name among `paths`, the first path in sorted order with that name."""
    by_name: dict[str, str] = {}
    for path in sorted(paths, reverse=True):
        by_name[calc_path_key(posixpath.basename(path))] = path
    return by_name


def _find_named(walks: Iterable[dict[str, str]], names: AbstractSet[str]) -> str | None:
    """Return the first path in sorted order among `walks`, each as _map_names gives it, whose file name is among `names`, or None."""
    return min((walk[name] for walk in walks for name in walk.keys() & names), default=None)


def _find_shadowed(
    records: dict[tuple[str, ...], _state.Record], new_paths: Iterable[str]
) -> dict[tuple[str, ...], str]:
    """Return, by the key of each record naming the file name of one of `new_paths`, the first such path in sorted order."""
    by_name = _map_names(new_paths)
    shadowed = {}
    for key, record in records.items():
        names = by_name.keys() & record.added_names
        if names:
            shadowed[key] = min(by_name[name] for name in names)
    return shadowed


class _Start:
    """What a worker takes with it, as it is handed a stale rule, from the tables only the mutex guards.

    `position` places the rule among those reached. `record` is the rule's last success, if any. `inputs_built` holds each output this batch built that the rule inputs or is ordered after, with its rule and the hash it left. `shadow_mark` counts the new files' names seen before the rule started. `reason_line` names why the rule executes, under -v, and is None otherwise.
    """

    __slots__ = ("inputs_built", "position", "reason_line", "record", "rule", "shadow_mark")

    def __init__(
        self,
        rule: Definition,
        position: int,
        record: _state.Record | None,
        inputs_built: tuple[tuple[str, Definition, str], ...],
        shadow_mark: int,
        reason_line: str | None,
    ) -> None:
        self.rule = rule
        self.position = position
        self.record = record
        self.inputs_built = inputs_built
        self.shadow_mark = shadow_mark
        self.reason_line = reason_line


class _Finished:
    """A rule whose recipe succeeded, until the engine has its outputs' hashes: its recipe, the inputs that moved under it, and its shadow mark."""

    __slots__ = ("moved", "recipe", "shadow_mark")

    def __init__(self, recipe: Recipe, moved: tuple[str, ...], shadow_mark: int) -> None:
        self.recipe = recipe
        self.moved = moved
        self.shadow_mark = shadow_mark


class _GiveRequest:
    """A task's request that the main thread give the output directory's lock, and the main thread's answer."""

    __slots__ = ("answered", "is_requested", "refusal")

    def __init__(self) -> None:
        self.is_requested = False
        self.answered = threading.Event()
        self.refusal: str | None = None


class _Builder:
    """The host of the dependency engine for one batch, in which a key is a path as normalize returns it.

    A batch is one engine session over the state as the batch found it: the rules among consecutive targets, then the task that follows them. A task may change any file, so what follows it is another batch, checked afresh, as a second invocation would.

    Every worker runs one loop: take the mutex, poll the engine, give the mutex back while hashing or executing, and take it again to answer. The mutex guards the engine and every table below it but the store batch's, and is never held across a read, a write, or a recipe. State writes and flushes each take turns under a lock of their own.
    """

    def __init__(self, invocation: Invocation, project: Project, *, is_dry: bool = False) -> None:
        """Start a batch, or where `is_dry`, a check: a session that answers each Run as failed without executing its recipe, so only the rules a build would check first are decided, and that saves nothing of the state but the hash cache."""
        self.invocation = invocation
        self.context = context = invocation.context
        self.project = project
        self.is_dry = is_dry
        self.state_path = context.state_path
        self.steps = {definition: step for step, definition in enumerate(project.definitions)}
        self.steps_by_key = {
            _state.calc_key(definition.keys): step
            for definition, step in self.steps.items()
            if not definition.is_task
        }
        with context.timing("state"):
            state = _state.load(self.state_path)
            # Read only to name why a rule executes.
            self.recorded_parts = (
                _state.load_parts(self.state_path) if context.is_verbose or is_dry else {}
            )
        self.output_keys = frozenset(project.producers_by_key)
        # A FileStore's path is an output of the rules writing to it, to the undeclared-path check.
        self.store_paths = {store: path for path, store in project.file_stores.items()}
        self.recipe_output_keys = self.output_keys | frozenset(project.file_stores)
        self.saved_declared = state.declared
        new_outputs = (
            self.output_keys - state.declared if state.declared is not None else frozenset()
        )
        declared = self.steps_by_key.keys()
        records = {key: record for key, record in state.records.items() if key in declared}
        try:
            shadowed, listing = _find_new_shadowed(context, records, state.listing, new_outputs)
            if not is_dry:
                undeclared = [key for key in {*state.records, *state.moved} if key not in declared]
                _state.remove(self.state_path, undeclared)
                _state.remove_shadowed(self.state_path, shadowed)
                _state.remove_stores(
                    self.state_path,
                    [store for store in state.stores if store not in project.stores],
                )
                if listing is not None:
                    _state.save_listing(self.state_path, listing)
        except OSError as error:
            raise FacereError(Diagnostic(None, f"{error}")) from error
        self.records = records
        # Why each rule with no record has none, for -v to name.
        self.moved = state.moved
        for key, new_path in shadowed.items():
            del records[key]
            self.moved[key] = _state.Unrecorded((), new_path)
        self.cache = HashCache(state.hashes, context.file_systems)
        self.stores = StoreBatch(
            project.stores, project.virtuals, state.stores, self.cache, self._note_calling
        )
        self._flush_lock = threading.Lock()
        self.producers = project.graph.producers
        self.crew = Crew(invocation.calc_jobs)
        self._mutex = threading.Lock()
        self._wake = threading.Condition(self._mutex)
        self._idle = 0
        self._state_lock = threading.Lock()
        self._snapshot_lock = threading.Lock()
        self._snapshot: Snapshot | None = None
        self.running: dict[int, Definition] = {}
        # Each rule that executed and awaits its Built.
        self.finishing: dict[int, _Finished] = {}
        # The rules that executed and wrote every output.
        self.succeeded: set[int] = set()
        self.total = 0
        # How many of the session's verdicts `invocation.reached` counts.
        self.counted = 0
        self.failed = 0
        # Whether a rule executed, which a task never sets, since a file a task adds must count as new.
        self.has_executed = False
        # The tree's listing as the batch's rules left it, taken once they are done, for commit to save.
        self.listing: frozenset[str] | None = None
        # The outputs this batch built, each a key of `invocation.built`.
        self.built: set[str] = set()
        # The files found new in a directory output, as _map_names gives them, one map per walk that found some.
        self.shadows: list[dict[str, str]] = []
        # Their paths, whose entries a check leaves unsaved, since an entry makes a file no longer new to the next session.
        self.found_new: set[str] = set()
        # The paths the session asked the hash of and found nothing at, for a watch.
        self.absent: set[str] = set()
        self.unsettled: list[tuple[int, Diagnostic]] = []
        self.ended: list[tuple[int, Diagnostic]] = []
        # By a path key's prefix up to its last slash, the rule outputting that directory or one holding it.
        self.holders: dict[str, Definition | None] = {}
        self._is_interrupted = False
        self._is_aborted = False
        self._crash: BaseException | None = None
        invocation.built = {
            path: built for path, built in invocation.built.items() if path in self.producers
        }
        # A check fails each stale rule, so it must keep going to check the rules beside it.
        self.engine = Engine(
            project.graph,
            keep_going=invocation.keep_going or is_dry,
            pool_sizes=project.pool_sizes,
        )
        self._load_traces()

    def build(
        self, rules: list[Definition], task: Definition | None, pending: list[Target]
    ) -> bool:
        """Bring `rules` up to date together, then execute `task`, if any, once the rules it inputs are too, and return whether the invocation may go on to the `pending` targets."""
        steps = [self.steps[rule] for rule in rules]
        upstream = () if task is None else self.project.graph.upstream[self.steps[task]]
        self._plan_total([*steps, *upstream], task, pending)
        try:
            if self.context.observed is not None:
                self._observe_sources([*steps, *upstream], task)
            self._build_steps([*steps, *upstream])
            # Outside `finally`, since an interrupt flushes nothing, leaving the rules whose values it drops unrecorded.
            with self.context.timing("commit"):
                failures = self._flush()
            for failure in failures:
                self._report(failure)
            if task is not None and self._can_execute(upstream):
                self._take_listing()
                self._run_task(task)
        except KeyboardInterrupt:
            self._interrupt()
            raise
        finally:
            summary = self.invocation.summary
            summary.unsettled.extend(diagnostic for _, diagnostic in sorted(self.unsettled))
            summary.ended.extend(diagnostic for _, diagnostic in sorted(self.ended))
            self.unsettled.clear()
            self.ended.clear()
            self.commit()
            self._end_timings()
        return self._can_go_on()

    def check(self, definitions: list[Definition]) -> Checked:
        """Decide, in a check, which rules `definitions` reach are stale and why, a task reaching the rules it inputs, and return what was found."""
        graph = self.project.graph
        steps: list[int] = []
        for definition in definitions:
            step = self.steps[definition]
            steps.extend(graph.upstream[step] if definition.is_task else [step])
        try:
            self._build_steps(steps)
        except KeyboardInterrupt:
            self._interrupt()
            raise
        finally:
            self.commit()
            self._end_timings()
        return self._find_checked(steps)

    def _find_checked(self, steps: list[int]) -> Checked:
        """Return what the check of `steps` found, each rule in definition order: why each stale rule executes, and for each rule a stale rule left unchecked, the rules upstream whose check failed it, each stale or missing an input. A stale rule never has another upstream, since its check waits on theirs."""
        engine = self.engine
        verdicts = engine.verdicts
        rules = self.project.definitions
        reached = sorted(engine.find_closure(steps))
        stale: dict[Definition, Explanation] = {}
        after: dict[Definition, list[Definition]] = {}
        for step in reached:
            verdict = verdicts.get(step)
            if verdict is None:
                upstream = engine.find_closure([step])
                failing = [
                    other
                    for other in sorted(upstream)
                    if other in verdicts and verdicts[other].reason is not Reason.CURRENT
                ]
                after[rules[step]] = [rules[other] for other in failing]
                continue
            explanation = self._explain(step, verdict)
            if explanation is not None:
                stale[rules[step]] = explanation
        return Checked([rules[step] for step in reached], stale, after)

    def commit(self) -> None:
        """Save what the batch learned beyond its records, while the invocation holds the lock: the tree as its rules left it, so a file their recipes wrote never counts as new while one its task wrote does, the hash cache, less the entries no rule reached where the batch reached every rule, the directory listings, and the outputs declared. Losing any of them costs only rebuilds and reads. A check saves the caches alone, keeping every hash cache entry, since it saw only what deciding read, and saving none of a file it found new, which only the build that drops the records it shadows may. Either then folds the state's log."""
        if not self.invocation.lock.is_held:
            return
        observed = self.context.observed
        with self.context.timing("commit"), self._state_lock, contextlib.suppress(OSError):
            if self.is_dry:
                changes = self.cache.take_changes(is_final=True)
                saved = {
                    path: entry
                    for path, entry in changes.saved.items()
                    if path not in self.found_new
                }
                _state.save_hashes(self.state_path, changes._replace(saved=saved))
                self._save_directories()
                _state.fold(self.state_path)
                return
            if observed is not None:
                self._add_observed(observed)
            self._take_listing()
            if self.listing is not None:
                _state.save_listing(self.state_path, self.listing)
            self._save_directories()
            if self._has_reached_every_rule():
                self.cache.drop_unseen()
            _state.save_hashes(self.state_path, self.cache.take_changes(is_final=True))
            if self.output_keys != self.saved_declared:
                _state.save_declared(self.state_path, self.output_keys)
                self.saved_declared = self.output_keys
            if observed is not None:
                observed.save(self.state_path)
            _state.fold(self.state_path)

    def _end_timings(self) -> None:
        """Count what the batch's hash cache did, and extend the critical path through what the batch executed, where --timings asks."""
        timings = self.context.timings
        if timings is None:
            return
        timings.add_hash_counts(*self.cache.get_counts())
        timings.end_batch(self.project.graph.upstream)

    def _save_directories(self) -> None:
        _state.save_directories(self.state_path, ensure_listings(self.context).take_changes())

    def _take_listing(self) -> None:
        """List the tree once, the first time after the batch's rules are done, where a rule executed and a record names a file a new one could shadow. The batch's task runs after it, so a file the task adds counts as new to the batch after it and to later invocations."""
        if self.listing is None and self.has_executed and _state.has_added_names(self.records):
            self.listing = frozenset(ensure_listings(self.context).iter_files(self.context.out_dir))

    def _note_calling(self, is_calling: bool) -> None:
        """Exempt the calling thread's recipe, if any, from the undeclared-path check while it calls a store's method."""
        recipe = self.context.find_rule_recipe()
        if recipe is not None:
            recipe.is_calling_store = is_calling

    def _flush(self, stores: AbstractSet[str] | None = None) -> list[StoreError]:
        """Write the values the finished rules set to `stores`, or to every store where None, store by store in definition order, then save the record of each rule once every store it writes to took its values, unless a new file shadowed it meanwhile, and what each store flushed holds. Return the failure of each store that failed, which leaves every rule writing to it unrecorded, out of the rules that succeeded, and its virtual outputs out of those this invocation built."""
        definitions = self.project.definitions
        with self._flush_lock:
            flushed = self.stores.flush(stores)
            with self._mutex:
                for step in flushed.failed:
                    self.records.pop(_state.calc_key(definitions[step].keys), None)
                    self.succeeded.discard(step)
                    for key in definitions[step].virtual_outputs:
                        self.invocation.built.pop(key, None)
                saved = [
                    (key, record)
                    for key, record in flushed.records
                    if self.records.get(key) is record
                ]
            if not self.invocation.lock.is_held:
                return flushed.failures
            with self._state_lock, contextlib.suppress(OSError):
                if saved:
                    records = [(key, record, self._calc_parts(key)) for key, record in saved]
                    _state.save(self.state_path, records, self.cache.take_changes())
                failed_stores = [failure.store.id for failure in flushed.failures]
                _state.remove_stores(self.state_path, failed_stores)
                _state.save_stores(self.state_path, flushed.stores)
        return flushed.failures

    def _observe_sources(self, steps: list[int], task: Definition | None) -> None:
        """Hash each input no rule outputs of `steps`, the rules they depend on, and `task`, then save what the cycle observed, so a watch stops this cycle on an edit to one before any rule reached it, as in its first cycle, which no earlier one tells what to poll."""
        observed = self.context.observed
        assert observed is not None
        closure = self.engine.find_closure(steps)
        if task is not None:
            closure.add(self.steps[task])
        steps_by_index = self.project.graph.steps
        # A watch observes no virtual source, whose content Facere knows only by its signature.
        sources = {
            key
            for step in closure
            for key in steps_by_index[step].inputs
            if key not in self.producers and key not in self.project.sources
        }
        absent = [path for path in sources if self.cache.fetch(path) is None]
        with self._mutex:
            self.absent.update(absent)
        if not self.invocation.lock.is_held:
            return
        with self._state_lock, contextlib.suppress(OSError):
            self._add_observed(observed)
            observed.save(self.state_path)

    def _add_observed(self, observed: Observed) -> None:
        """Add to `observed` what the session saw, leaving out the outputs of every rule not up to date."""
        with self._mutex:
            absent = set(self.absent)
            failed = [
                step
                for step, verdict in self.engine.verdicts.items()
                if verdict.reason is not Reason.CURRENT and step not in self.succeeded
            ]
        failed_outputs = [
            output for step in failed for output in self.project.definitions[step].outputs
        ]
        observed.add_session(self.cache, absent, self.producers, failed_outputs)

    def validate_built_intact(self) -> None:
        """Fail the first output or virtual output this invocation built whose content changed after its rule finished, which only an undeclared write explains, or the store whose method failed while checking one. One that vanished passes, since the next invocation rebuilds it."""
        try:
            failure = self._find_damaged()
        except StoreError as error:
            self._report(error)
            return
        if failure is not None:
            self._report(failure)

    def _load_traces(self) -> None:
        """Give the engine each record's trace, ordering its rule after the rule that outputs each path it found, a directory holding one, or a path differing from one only in case."""
        unheld: set[str] = set()
        for key, record in self.records.items():
            follows = []
            for path, _ in record.trace.found:
                producer = None if path in unheld else self._find_producer(path)
                if producer is None:
                    unheld.add(path)
                else:
                    follows.append(producer.outputs[0])
            self.engine.load_trace(self.steps_by_key[key], record.trace, follows)

    def _interrupt(self) -> None:
        """Kill every running command, leave every executing rule unrecorded, and note each recipe this ended."""
        self.context.commands.kill()
        with self._mutex:
            self._is_interrupted = True
            self.engine.stop()
            running = sorted(self.running.items())
            self._notify()
        self.invocation.summary.ended.extend(
            Diagnostic(definition.location, f"interrupted {definition.label}")
            for _, definition in running
        )
        deadline_s = time.monotonic() + _INTERRUPT_GRACE_S
        with contextlib.suppress(KeyboardInterrupt):
            self.crew.wait(lambda: time.monotonic() < deadline_s)
        self.invocation.output.end_hold()

    def _plan_total(self, steps: list[int], task: Definition | None, pending: list[Target]) -> None:
        """Count what the invocation will have reached once the `pending` targets are built too, as far as the project now loaded tells."""
        root = self.context.root
        self.total = self.invocation.reached + len(self.engine.find_closure(steps))
        while task is not None:
            self.total += 1
            rules, task, pending = take_batch(self.project, root, pending)
            later = [self.steps[rule] for rule in rules]
            if task is not None:
                later.extend(self.project.graph.upstream[self.steps[task]])
            self.total += len(self.engine.find_closure(later))

    def _has_reached_every_rule(self) -> bool:
        """Say whether the session checked every rule the project defines and nothing failed or ended early, so it saw every file a no-op reads."""
        if self._is_interrupted or self._is_aborted or self._crash is not None:
            return False
        if self.invocation.signals.is_stop_requested:
            return False
        with self._mutex:
            if self.failed:
                return False
            verdicts = self.engine.verdicts
            return all(step in verdicts for step in self.steps_by_key.values())

    def _can_go_on(self) -> bool:
        if self.invocation.signals.is_stop_requested or self._is_aborted:
            return False
        return self.invocation.keep_going or not self.failed

    def _can_execute(self, upstream: Iterable[int]) -> bool:
        """Say whether a task may execute, whose rules `upstream` must each have been found current or built."""
        if not self._can_go_on():
            return False
        verdicts = self.engine.verdicts
        return all(
            step in self.succeeded or (step in verdicts and verdicts[step].reason is Reason.CURRENT)
            for step in upstream
        )

    def _build_steps(self, steps: Iterable[int]) -> None:
        """Bring `steps` up to date by answering the engine's events until it has none."""
        steps = list(steps)
        definitions = self.project.definitions
        self.stores.need(
            key
            for step in sorted(self.engine.find_closure(steps))
            for key in (*definitions[step].virtual_inputs, *definitions[step].virtual_outputs)
        )
        with self._mutex:
            self.engine.request(steps)
        try:
            first = self._work(None, is_main=True)
            if first is not None:
                with self.context.timing("execute"):
                    self._add_worker(first)
                    self.crew.wait(self._on_wake)
            if self._crash is not None:
                raise self._crash
        finally:
            with self._mutex:
                self._count_checked()

    def _on_wake(self) -> bool:
        """Stop the engine once a signal asked for a graceful stop, so the rules executing finish and no other starts."""
        if self.invocation.signals.is_stop_requested:
            with self._mutex:
                self.engine.stop()
                self._notify()
        return True

    def _guard(self, work: Callable[[], None]) -> None:
        """Call `work` on a worker thread, and keep whatever it raises, a bug of Facere's own, for the main thread to raise."""
        try:
            work()
        except BaseException as error:  # noqa: BLE001 - the main thread raises it
            with self._mutex:
                self._crash = self._crash or error
                self.engine.stop()
                self._notify()

    def _work(
        self, first: Run | NeedDigests | None, *, is_main: bool = False
    ) -> Run | NeedDigests | None:
        """Answer the engine's events, starting with `first`, until it has none.

        The main thread executes no recipe and calls no signature, so where `is_main` the first Run handed out, or NeedDigests naming a virtual source, is returned unanswered instead, for a worker to start with.
        """
        signals = self.invocation.signals
        engine = self.engine
        # Only the main thread's hashing is a phase of its own, since a worker's runs beside recipes.
        timings = self.context.timings if is_main else None
        while True:
            with self._mutex:
                # Read here too, since the main thread reads it only each time its wait wakes.
                if signals.is_stop_requested:
                    engine.stop()
                event = first or self._poll()
                first = None
                if event is Pause.DONE:
                    self._notify()
                    return None
                start = None
                unsaved = None
                if type(event) is Run and self.is_dry:
                    # The engine keeps the verdict, and skips every rule downstream.
                    engine.finish(event.step, Status.FAILED)
                    self._notify()
                    continue
                if type(event) is Run:
                    if is_main:
                        return event
                    start = self._start(event)
                elif type(event) is Built:
                    unsaved = self._answer_built(event.step, event.trace)
                elif type(event) is NeedDigests and not self.project.sources.keys().isdisjoint(
                    event.keys
                ):
                    # A signature may be slow, so it runs on a worker, and another takes the next event meanwhile.
                    if is_main:
                        return event
                    if not self._idle:
                        self._add_worker()
            if start is not None:
                self._run(event.step, start)
                continue
            try:
                if type(event) is NeedDigests:
                    self._observe(event.keys, timings)
                elif type(event) is Built:
                    if unsaved is not None:
                        self._record(*unsaved)
                    # Counted after the save, if any, since a rule whose save fails counts as failed instead.
                    with self._mutex:
                        self.invocation.summary.rules_run += 1
                else:
                    assert type(event) is Failed
                    self._answer_failed(event)
            except OSError as error:
                rule = self.project.definitions[event.step]
                self._abort(event.step, _RecipeFailure(rule, reason=f"{error}"))
            except StoreError as error:
                self._abort(event.step, error)

    def _notify(self) -> None:
        """Wake the workers waiting for an event, after an answer. Call it with the mutex held."""
        if self._idle:
            self._wake.notify_all()

    def _add_worker(self, first: Run | NeedDigests | None = None) -> None:
        """Start a worker, unless as many as may execute at once already do."""

        def work() -> None:
            self._work(first)

        self.crew.try_add(lambda: self._guard(work))

    def _poll(self) -> Run | NeedDigests | Built | Failed | Literal[Pause.DONE]:
        """Return the engine's next event, waiting with the mutex given back while other workers hold what everything left waits on."""
        while True:
            if self._crash is not None:
                return Pause.DONE
            event = self.engine.poll()
            if event is Pause.DONE or not isinstance(event, Pause):
                return event
            # An event no worker could answer leaves the engine waiting on it for good.
            if self._is_aborted and not self.running and not self.finishing:
                return Pause.DONE
            self._idle += 1
            self._wake.wait()
            self._idle -= 1

    def _start(self, run: Run) -> _Start:
        """Count the stale rule `run` names as executing, and start another worker unless one is waiting for work."""
        step = run.step
        rule = self.project.definitions[step]
        graph = self.project.graph
        built = self.invocation.built
        inputs_built = tuple(
            (output, *built[output])
            for output in (*graph.steps[step].inputs, *graph.steps[step].order_only)
            if output in self.built
        )
        position = self.invocation.reached + len(self.engine.verdicts) - self.counted
        self.running[step] = rule
        self.has_executed = True
        if not self._idle:
            self._add_worker()
        key = _state.calc_key(rule.keys)
        reason_line = None
        if self.context.is_verbose:
            explanation = self._explain(step, run.verdict)
            if explanation is not None:
                reason_line = format_explanation(rule.label, explanation)
        return _Start(
            rule, position, self.records.get(key), inputs_built, len(self.shadows), reason_line
        )

    def _explain(self, step: int, verdict: Verdict) -> Explanation | None:
        """Return why the rule at `step`, whose check gave `verdict`, executes. Call it with the mutex held, before the rule's Built can change what it reads."""
        rule = self.project.definitions[step]
        key = _state.calc_key(rule.keys)
        unrecorded = self.moved.get(key, _NOTHING_UNRECORDED)
        changed_values = None
        if verdict.reason is Reason.STEP_CHANGED:
            changed_values = find_changed_values(
                self.recorded_parts.get(key), self.project.fingerprints[rule]
            )
        return explain(
            verdict,
            self.project.graph.steps[step].inputs,
            unrecorded.moved,
            unrecorded.shadowed_by,
            changed_values,
            self.project.show,
        )

    def _count_checked(self) -> None:
        """Count the rules checked since the last count, which holds even when a failure or an interrupt ends the build."""
        checked = list(self.engine.verdicts.items())[self.counted :]
        self.counted += len(checked)
        self.invocation.reached += len(checked)
        self.invocation.summary.outputs_current += sum(
            len(self.project.definitions[step].keys)
            for step, verdict in checked
            if verdict.reason is Reason.CURRENT
        )

    def _answer_failed(self, event: Failed) -> None:
        failure = self._build_missing_failure(event)
        self.stores.remove_values(self.project.definitions[event.step].virtual_outputs)
        with self._mutex:
            self.finishing.pop(event.step, None)
            self._notify()
        self._fail(failure)

    def _observe(self, keys: Iterable[str], timings: "Timings | None" = None) -> None:
        """Tell the engine the hash of what is at each path of `keys`: of an output read afresh, of a FileStore's file once the values written to it are flushed, and of any other path as the session first saw it, and the digest of each virtual output and virtual source among them. Each output and virtual output among them whose rule awaits its Built counts as built by this invocation. Raises StoreError.

        Where `timings` is given, the call is on the main thread, and what it spends hashing counts as the `hash` phase.
        """
        start_s = 0.0 if timings is None else time.perf_counter()
        new_files: list[str] = []
        producers = self.producers
        fetch = self.cache.fetch
        built: list[tuple[str, Hashed]] = []
        virtuals = self.project.virtuals
        sources = self.project.sources
        keys = tuple(keys)
        virtual_keys = [key for key in keys if key in virtuals]
        source_keys = [key for key in keys if key in sources] if sources else []
        paths = keys
        if len(virtual_keys) + len(source_keys) == len(keys):
            # Each rule of a store's no-op asks for one virtual output alone, so this is its hot path.
            paths = ()
        elif virtual_keys or source_keys:
            paths = tuple(key for key in keys if key not in virtuals and key not in sources)
        if paths:
            self._flush_file_stores(paths)
        digests: dict[str, str | None] = {}
        for path in paths:
            if path not in producers:
                hashed = fetch(path)
            else:
                hashed = fetch(path, Look.AGAIN, new_files)
                if hashed is not None:
                    built.append((path, hashed))
            digests[path] = None if hashed is None else hashed.digest
        absent = [path for path, digest in digests.items() if digest is None]
        # Most calls name no virtual key, and asking the stores would take two locks for nothing.
        virtual_digests: dict[str, str | None] = {}
        finishing: set[str] = set()
        if virtual_keys:
            virtual_digests, finishing = self._observe_virtual(virtual_keys)
            digests.update(virtual_digests)
        if source_keys:
            signatures = self.invocation.signatures
            digests.update((key, signatures.fetch_digest(key, sources[key])) for key in source_keys)
        if timings is not None:
            timings.add("hash", time.perf_counter() - start_s)
        shadowed: dict[tuple[str, ...], str] = {}
        with self._mutex:
            if self.context.observed is not None:
                self.absent.update(absent)
            if new_files:
                shadowed = self._forget_shadowed(new_files)
            for path, hashed in built:
                step = producers[path]
                if step in self.finishing:
                    self.built.add(path)
                    self.invocation.built[path] = (self.project.definitions[step], hashed.digest)
            # Kept out of `self.built`, which the check before a recipe starts reads: fac.read returns the value the writer set, whatever its store holds now.
            for key in finishing:
                digest = virtual_digests[key]
                if digest is not None:
                    self.invocation.built[key] = (self.project.definitions[producers[key]], digest)
            self.engine.give_digests(digests)
            self._notify()
        if shadowed and not self.is_dry:
            with self._state_lock:
                _state.remove_shadowed(self.state_path, shadowed)

    def _flush_file_stores(self, paths: Iterable[str]) -> None:
        """Flush each FileStore whose file is among `paths`, which a rule reading the whole file inputs, so its hash holds every value written to it. Print the failure of each store that failed but the last, and raise that one as StoreError."""
        file_stores = self.project.file_stores
        if not file_stores:
            return
        keys = {calc_path_key(path) for path in paths}
        stores = {file_stores[key] for key in keys if key in file_stores}
        if not stores:
            return
        failures = self._flush(stores)
        if not failures:
            return
        for failure in failures[:-1]:
            self._report(failure)
        raise failures[-1]

    def _observe_virtual(self, keys: list[str]) -> tuple[dict[str, str | None], set[str]]:
        """Return the digest of each virtual output of `keys`: as its rule's recipe set it where that rule awaits its Built, else as its store holds it, and those of `keys` whose rule awaits its Built. Raises StoreError."""
        with self._mutex:
            finishing = {key for key in keys if self.producers[key] in self.finishing}
        return self.stores.fetch_digests(keys, finishing), finishing

    def _forget_shadowed(self, new_files: list[str]) -> dict[tuple[str, ...], str]:
        """Forget at once each record a file new in a directory output shadows, and return that file by the key of each, to forget in the saved state too. A rule executing now is judged against the names as it is recorded."""
        self.shadows.append(_map_names(new_files))
        self.found_new.update(new_files)
        shadowed = _find_shadowed(self.records, new_files)
        for key, new_path in shadowed.items():
            del self.records[key]
            self.engine.forget_trace(self.steps_by_key[key])
            self.moved[key] = _state.Unrecorded((), new_path)
        return shadowed

    def _remove_saved(self, keys: list[tuple[str, ...]]) -> None:
        with self._state_lock:
            _state.remove(self.state_path, keys)

    def _run(self, step: int, start: _Start) -> None:
        """Execute the recipe of the stale rule at `step`, and tell the engine how it ended and what it reported."""
        try:
            recipe, moved = self._execute_rule(step, start)
        except _RecipeFailure as failure:
            self._fail(failure, step)
            return
        except OSError as error:
            self._fail(_RecipeFailure(start.rule, reason=f"{error}"), step)
            return
        except _EndedError:
            with self._mutex:
                del self.running[step]
                self.engine.finish(step, Status.FAILED)
                self._notify()
            return
        self.invocation.output.write(recipe.output)
        with self._mutex:
            del self.running[step]
            if self._is_interrupted:
                # A recipe that outlived the interrupt's kill saw its commands die, so nothing of it is kept.
                self.engine.finish(step, Status.FAILED)
            else:
                self.finishing[step] = _Finished(recipe, moved, start.shadow_mark)
                self.stores.add_values(recipe.values)
                status = Status.UNSETTLED if moved else Status.OK
                self.engine.finish(step, status, sorted(recipe.reported))
            self._notify()

    def _execute_rule(self, step: int, start: _Start) -> tuple[Recipe, tuple[str, ...]]:
        """Execute the rule's recipe and return it with the inputs that moved under it."""
        rule = start.rule
        self._validate_inputs_intact(start)
        before = {path: self.cache.fetch(path) for path in rule.inputs}
        if start.record is not None:
            self._remove_saved([_state.calc_key(rule.keys)])
            before.update((path, self.cache.fetch(path)) for path, _ in start.record.trace.found)
        for output in rule.outputs:
            os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
        self._announce(rule, start.position)
        snapshot = self._ensure_snapshot()
        recipe = self._execute(rule, reason_line=start.reason_line)
        with self._mutex:
            producers = {path: self._find_producer(path) for path in recipe.reported}
        for path in sorted(recipe.reported):
            self._validate_ordered(step, path, producers[path], recipe)
        return recipe, self._find_moved_inputs(recipe, before, producers, snapshot)

    def _ensure_snapshot(self) -> Snapshot:
        """Return the snapshot, taken before the session's first recipe starts, since every worker asks for it first."""
        with self._snapshot_lock:
            if self._snapshot is None:
                out_dir = self.context.out_dir
                files = ensure_listings(self.context).iter_files(out_dir)
                self._snapshot = Snapshot(self.cache, out_dir, files)
            return self._snapshot

    def _answer_built(
        self, step: int, trace: Trace | None
    ) -> tuple[tuple[str, ...], _state.Record | _state.Unrecorded] | None:
        """Count the rule at `step`, which executed and wrote every output, as succeeded, keeping its `trace` as its record, or where it must stay stale, why: the inputs that moved, and the new file that may shadow one it read. Hold its values for a flush. Return, by the rule's key, what `_record` must save, or None where its record waits for its values to reach their stores.

        Call it with the mutex held, in the hold that polled the Built: the engine has already freed the rules after it, and a flush that one of them starts must find its values held.
        """
        rule = self.project.definitions[step]
        key = _state.calc_key(rule.keys)
        finished = self.finishing.pop(step)
        recipe, moved, shadow_mark = finished.recipe, finished.moved, finished.shadow_mark
        self.succeeded.add(step)
        # A file found new while the recipe executed may shadow one it read, and its tool may have searched before or after.
        shadowed_by = _find_named(self.shadows[shadow_mark:], recipe.reported_names)
        record = None
        unrecorded = _state.Unrecorded(moved, shadowed_by)
        if trace is not None and shadowed_by is None:
            record = self.records[key] = _state.Record(trace, tuple(sorted(recipe.reported_names)))
            self.moved.pop(key, None)
        else:
            self._leave_unrecorded(step, rule, key, unrecorded)
        if rule.virtual_outputs:
            self.stores.hold(step, rule.virtual_outputs, key, record)
        self._notify()
        if record is None:
            return key, unrecorded
        if rule.virtual_outputs:
            return None
        return key, record

    def _record(self, key: tuple[str, ...], saved: _state.Record | _state.Unrecorded) -> None:
        """Save, under the rule key `key`, the record of a rule that executed, or why it stays stale."""
        with self._state_lock:
            changes = self.cache.take_changes()
            if isinstance(saved, _state.Record):
                _state.save(self.state_path, [(key, saved, self._calc_parts(key))], changes)
            else:
                _state.save_moved(self.state_path, key, saved, changes)

    def _calc_parts(self, key: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """Return the parts of the fingerprint of the rule outputting `key`, as its record keeps them."""
        rule = self.project.definitions[self.steps_by_key[key]]
        return self.project.fingerprints[rule].to_parts()

    def _leave_unrecorded(
        self, step: int, rule: Definition, key: tuple[str, ...], unrecorded: _state.Unrecorded
    ) -> None:
        """Leave `rule` stale, keeping why, and warn where an input that moved also changed during the rule's last execution, since a rule whose own tool changes its input never settles."""
        self.records.pop(key, None)
        last = self.moved.get(key, _NOTHING_UNRECORDED).moved
        repeated = [path for path in unrecorded.moved if path in last]
        if repeated:
            message = f"{rule.label} stays stale: {self.project.show(repeated[0])} changed while its recipe executed, in this execution and its last"
            self.unsettled.append((step, Diagnostic(rule.location, message)))
        self.moved[key] = unrecorded

    def _build_missing_failure(self, event: Failed) -> _RecipeFailure:
        rule = self.project.definitions[event.step]
        if event.missing is Missing.INPUT:
            return self._build_input_failure(rule, event.key)
        if event.missing is Missing.FOUND:
            reason = f"its recipe reported reading {event.key}, which it then removed"
            return _RecipeFailure(rule, reason=reason)
        missing = [output for output in sorted(rule.outputs) if self.cache.fetch(output) is None]
        missing.extend(
            self.project.show(key)
            for key in rule.virtual_outputs
            if not self.stores.is_written(key)
        )
        reason = f"its recipe succeeded without writing {', '.join(missing or [self.project.show(event.key)])}"
        return _RecipeFailure(rule, reason=reason)

    def _build_input_failure(self, rule: Definition, key: str) -> _RecipeFailure:
        """Return the failure of `rule`, whose input `key` has nothing there, or is a virtual source whose signature failed, whose exception only the first rule it fails prints."""
        signatures = self.invocation.signatures
        failure = signatures.find_failure(key)
        if failure is None:
            return _RecipeFailure(rule, reason=f"its input {self.project.show(key)} is missing")
        reason = f"the signature of its input {self.project.show(key)} {failure.reason}"
        error = failure.error if signatures.add_shown(key) else None
        return _RecipeFailure(rule, error=error, reason=reason)

    def _fail(self, failure: _RecipeFailure, running_step: int | None = None) -> None:
        """Print `failure` and count it, telling the engine where the rule at `running_step` was executing."""
        if not self._is_interrupted:
            self._report(failure)
        if running_step is None:
            return
        with self._mutex:
            del self.running[running_step]
            self.engine.finish(running_step, Status.FAILED)
            self._notify()

    def _abort(self, step: int, failure: "_RecipeFailure | StoreError") -> None:
        """Print `failure`, which left the engine an event about `step` that no worker can answer, and end the session once the rules executing finish."""
        self._report(failure)
        with self._mutex:
            self.finishing.pop(step, None)
            self._is_aborted = True
            self.engine.stop()
            self._notify()

    def _report(self, failure: "_RecipeFailure | StoreError") -> None:
        with self._mutex:
            self.failed += 1
            self.invocation.summary.failed += 1
        start_dir = self.invocation.start_dir
        if isinstance(failure, StoreError):
            self.invocation.output.write(_format_store_failure(failure, start_dir))
        else:
            self.invocation.output.write(_format_failure(failure, start_dir))

    def _validate_inputs_intact(self, start: _Start) -> None:
        """Fail the rule without executing it where an output this batch built, which it inputs or is ordered after, changed or vanished since its rule finished.

        Other recipes execute meanwhile, so this vouches only for the moment the recipe starts. A change after it leaves the rule unrecorded, as any input changed during a recipe does, and fails the invocation as it ends.
        """
        for output, producer, digest in start.inputs_built:
            damage = self._find_damage(output, digest)
            if damage is not None:
                raise _RecipeFailure(
                    start.rule,
                    reason=f"its input {output} {damage} after {producer.label} finished",
                    notes=(Note(producer.location, f"{producer.label} outputs {output}"),),
                )

    def _find_damage(self, output: str, digest: str) -> _Damage | None:
        """Return how `output` differs from the content with hash `digest` that its rule left, or None where it doesn't."""
        current = self.cache.fetch(output, Look.CHECK)
        return _calc_damage(None if current is None else current.digest, digest)

    def _find_damaged(self) -> _RecipeFailure | None:
        """Return the failure of the first output or virtual output this invocation built whose content changed after its rule finished, noting the others. Raises StoreError."""
        built = self.invocation.built
        virtuals = self.project.virtuals
        held = self.stores.check_digests([key for key in built if key in virtuals])
        damaged: list[tuple[str, Definition]] = []
        for key, (rule, digest) in built.items():
            if key in held:
                damage = _calc_damage(held[key], digest)
            else:
                damage = self._find_damage(key, digest)
            if damage is _Damage.CHANGED:
                damaged.append((self.project.show(key), rule))
        if not damaged:
            return None
        (output, rule), *others = damaged
        notes = tuple(
            Note(other.location, f"{other_output}, which {other.label} output, changed too")
            for other_output, other in others
        )
        reason = f"its output {output} changed after it finished"
        return _RecipeFailure(rule, reason=reason, notes=notes)

    def _find_moved_inputs(
        self,
        recipe: Recipe,
        before: dict[str, Hashed | None],
        producers: dict[str, Definition | None],
        snapshot: Snapshot,
    ) -> tuple[str, ...]:
        """Return the inputs that changed while the recipe executed, even where the content changed back, so recording the rule would claim it current for files its tool never read.

        `before` holds what the engine was told of each declared input and each found input in the rule's record. A file first reported has none, since its tool read it before the recipe could report it, so it compares with the snapshot, or where a rule outputs it, with what the engine was told of it, unless the recipe wrote it in Python itself. Each comparison leaves what the session saw as it is, since other recipes compare against it at the same time. A virtual input counts as moved where a read in this batch returned it with a digest other than the engine was told.
        """
        moved = {
            path for path, hashed in before.items() if self.cache.fetch(path, Look.CHECK) != hashed
        }
        moved.update(self.stores.find_moved(recipe.virtual_inputs.values()))
        for path in recipe.reported - before.keys():
            if calc_path_key(path) in recipe.written:
                continue
            if producers[path] is not None:
                has_moved = self.cache.has_moved(path)
            else:
                has_moved = snapshot.has_moved(path)
            if has_moved:
                moved.add(path)
        return tuple(sorted(moved))

    def _validate_ordered(
        self, step: int, path: str, producer: Definition | None, recipe: Recipe
    ) -> None:
        """Fail the rule at `step`, whose recipe reported reading `path`, which `producer` outputs, unless it declares an input that orders it after that rule."""
        rule = self.project.definitions[step]
        if producer is None or producer is rule:
            return
        if self.steps[producer] in self.project.graph.upstream[step]:
            return
        raise _RecipeFailure(
            rule,
            reason=f"its recipe reported reading {path}, though no fac.Input or fac.OrderOnly parameter orders it after the rule that outputs it",
            notes=(Note(producer.location, f"{producer.label} outputs {path}"),),
            output=recipe.output,
        )

    def _find_producer(self, path: str) -> Definition | None:
        """Return the rule that outputs `path`, or a directory holding it. Call it with the mutex held, or before any worker starts."""
        producers_by_key = self.project.producers_by_key
        key = calc_path_key(path)
        if key in producers_by_key:
            return producers_by_key[key]
        prefix = key[: key.rfind("/") + 1]
        if prefix not in self.holders:
            self.holders[prefix] = next(
                (
                    producers_by_key[ancestor]
                    for ancestor in iter_self_and_parents(posixpath.dirname(key))
                    if ancestor in producers_by_key
                ),
                None,
            )
        return self.holders[prefix]

    def _announce(self, definition: Definition, position: int) -> None:
        self.invocation.output.show_status(f"[{position}/{self.total}] {definition.label}")

    def _build_recipe(self, definition: Definition) -> Recipe:
        root = self.context.root
        data_paths = {
            calc_path_key(normalize(text, root))
            for value in definition.text_values.values()
            for text in iter_strings(value)
            if text
        }
        virtuals = self.project.virtuals
        store_paths = [
            self.store_paths[virtuals[key].store]
            for key in definition.virtual_outputs
            if virtuals[key].store in self.store_paths
        ]
        tracked = map(calc_path_key, (*definition.inputs, *definition.outputs))
        return Recipe(
            is_task=definition.is_task,
            tracked=frozenset([*tracked, *store_paths]),
            order_only=frozenset(map(calc_path_key, definition.order_only)),
            exempt=frozenset(data_paths),
            shared_modules=self.project.shared_modules,
            output_keys=self.recipe_output_keys,
            console=self.context.settings.consoles.get(definition.fac_py, Console.AFTER),
            virtual_inputs={virtual: key for key, virtual in definition.virtual_inputs.items()},
            virtual_outputs={virtual: key for key, virtual in definition.virtual_outputs.items()},
            read_virtual_cb=self.stores.read,
        )

    def _execute(
        self,
        definition: Definition,
        task_args: tuple[str, ...] | None = None,
        reason_line: str | None = None,
    ) -> Recipe:
        """Call the recipe of `definition` on this thread, raising _RecipeFailure where it fails, and _EndedError where an interrupt or a stop ended it. Its output starts with `reason_line` on stderr, where given."""
        args, kwargs = definition.calc_call(task_args)
        recipe = self._build_recipe(definition)
        if reason_line is not None:
            recipe.output.append((True, f"{reason_line}\n"))
        timings = self.context.timings
        timing = (
            contextlib.nullcontext()
            if timings is None
            else timings.executing(definition, self.steps[definition])
        )
        try:
            with timing, self.context.executing(recipe):
                definition.fn(*args, **kwargs)
        except BaseException as error:  # noqa: BLE001 - whatever a recipe raises fails it
            is_ended = self.context.commands.is_ended(definition.is_task)
            if isinstance(error, KeyboardInterrupt) and is_ended:
                raise _EndedError from None
            if recipe.undeclared is None and recipe.misuse is None:
                raise _RecipeFailure(definition, error=error, output=recipe.output) from error
        if recipe.misuse is not None:
            raise _RecipeFailure(definition, reason=recipe.misuse, output=recipe.output)
        if recipe.undeclared is not None:
            path, reason = recipe.undeclared
            with self._mutex:
                producer = self._find_producer(path)
            notes = (
                (Note(producer.location, f"{producer.label} outputs {path}"),) if producer else ()
            )
            raise _RecipeFailure(definition, reason=reason, notes=notes, output=recipe.output)
        return recipe

    def _run_task(self, task: Definition) -> None:
        """Execute `task` alone on a thread of its own, giving the lock on its request, and on a graceful stop asking its commands to end, then killing them."""
        invocation = self.invocation
        commands = self.context.commands
        step = self.steps[task]
        invocation.reached += 1
        self._announce(task, invocation.reached)
        give = _GiveRequest()
        failures: list[_RecipeFailure | _EndedError] = []
        kill_at_s: float | None = None

        def work() -> None:
            try:
                self._execute(task, invocation.task_args)
            except (_RecipeFailure, _EndedError) as failure:
                failures.append(failure)

        def request_give() -> None:
            if not give.is_requested:
                give.is_requested = True
                self.crew.wake()
            give.answered.wait()
            if give.refusal is not None:
                raise RuntimeError(give.refusal)

        def on_wake() -> bool:
            nonlocal kill_at_s
            if give.is_requested and not give.answered.is_set():
                self._give_lock(give)
            if not invocation.signals.is_stop_requested:
                return True
            now_s = time.monotonic()
            if kill_at_s is None:
                commands.stop_tasks()
                kill_at_s = now_s + _STOP_GRACE_S
            elif now_s >= kill_at_s:
                commands.kill()
            # A recipe that outlives its killed commands is left behind.
            return now_s < kill_at_s + _INTERRUPT_GRACE_S

        if self.context.observed is not None:
            # A task may never end, so the watch learns now what to wait on.
            self.commit()
        with self._mutex:
            self.running[step] = task
        self.context.give_lock_cb = request_give
        try:
            with self.context.timing("execute"):
                self.crew.try_add(lambda: self._guard(work))
                has_ended = self.crew.wait(on_wake)
        finally:
            self.context.give_lock_cb = None
        with self._mutex:
            del self.running[step]
        if self._crash is not None:
            raise self._crash
        failure = failures[0] if failures else None
        # On Windows the console can end a task's commands before this thread wakes to ask them to.
        if (
            not has_ended
            or isinstance(failure, _EndedError)
            or (failure is not None and invocation.signals.is_stop_requested)
        ):
            self.ended.append((step, Diagnostic(task.location, f"stopped {task.label}")))
        elif failure is not None:
            self._report(failure)
        else:
            invocation.summary.tasks_run += 1

    def _give_lock(self, give: _GiveRequest) -> None:
        """Answer a task's request for the lock to be given: save the state, then give the lock unless an output or virtual output this invocation built changed since its rule finished, which no later check could tell from another invocation's rebuild, or a store's method failed while checking one."""
        self.commit()
        give.refusal = self._find_give_refusal()
        if give.refusal is None:
            self.invocation.lock.give()
        give.answered.set()

    def _find_give_refusal(self) -> str | None:
        """Return why the lock must stay held, naming the output this invocation built that changed since its rule finished, or the store whose method failed while checking one, or None where it may be given."""
        try:
            damaged = self._find_damaged()
        except StoreError as error:
            return f"fac.give_lock keeps the lock, since store {error.store.name} failed: its {error.method} {error.reason}"
        if damaged is None:
            return None
        return f"fac.give_lock keeps the lock, since {damaged.definition.label} failed: {damaged.reason}"

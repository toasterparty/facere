"""What one invocation of fac shares between collection, recipes, and Facere's public functions."""

import contextlib
import enum
import os
import posixpath
import sys
import threading
from collections.abc import Callable, Container, Generator, Iterator, Mapping
from typing import TYPE_CHECKING, NamedTuple

from facere._filesystem import FileSystems

if TYPE_CHECKING:
    from facere._cache import DirectoryListings
    from facere._command import Commands
    from facere._observed import Observed
    from facere._output import Output
    from facere._timings import Phase, Timings

FAC_PY_NAME = "fac.py"
STATE_DIR_NAME = ".fac"
_STATE_FILE_NAME = "state.db"
_PYCACHE_DIR_NAME = "pycache"
_UNTIMED = contextlib.nullcontext()


class Kind(enum.Enum):
    INPUT = enum.auto()
    OUTPUT = enum.auto()
    ORDER_ONLY = enum.auto()
    ARGS = enum.auto()


class Console(enum.Enum):
    """How a command `fac.run` runs meets the terminal, given as `fac.run(..., console=fac.Console.LIVE)`.

    `LIVE` shares Facere's standard input, output, and error, so the command prints as it runs and may prompt. It is a task's default. In a rule, one such command runs at a time, holding the terminal while other rules' output waits, and it fails at once where Facere's standard input or error is no terminal. `AFTER` captures the output and prints it once the rule finishes, and is a rule's default unless `fac.console` sets another. `ON_FAILURE` captures the output and prints it only where the command's failure fails the recipe, and `fac -q` runs every command not running `LIVE` this way. A captured command reads an empty stdin unless `stdin=` names a file, and has no terminal to prompt on. In both captured modes a failing command's output travels in the raised error, so a failure the recipe catches prints nothing.
    """

    LIVE = enum.auto()
    AFTER = enum.auto()
    ON_FAILURE = enum.auto()


class Location(NamedTuple):
    path: str
    line: int
    column: int


class FacPy(NamedTuple):
    """A fac.py the invocation loads: `path` absolute, `relative` to the root with `/`, as `lib/fac.py`, and `scope` the name parts of its directory, `()` for the root's, or None where a directory on its path gives no name part."""

    path: str
    relative: str
    scope: tuple[str, ...] | None


class Declaration(NamedTuple):
    """One application of @fac.rule or @fac.task, as the decorator received it.

    `fac_py` is the fac.py loading when the decorator ran, `location` the innermost line of it that led to the declaration, and `origin` the decorator's own line, which differs when a module declared it.
    """

    fac_py: FacPy
    is_task: bool
    fn: Callable[..., object]
    name: str | None
    is_default: bool
    is_always: bool
    pool: object
    rows: tuple[object, ...] | None
    values: dict[str, object]
    location: Location
    origin: Location


class GroupDeclaration(NamedTuple):
    """One call of fac.group or scope.group: the group's name `parts`, from the outermost scope holding it, and whether each part is a default of the scope holding it, as fac.Scope's `defaults` are, so the last is the group's own; its `targets` as typed on the command line; and the `fac_py` loading, at `location`, its innermost line that led to the call, and `origin`, the call's own line, as a Declaration has them."""

    parts: tuple[str, ...]
    defaults: tuple[bool, ...]
    targets: tuple[str, ...]
    fac_py: FacPy
    location: Location
    origin: Location


class UndeclaredUse(NamedTuple):
    path: str
    reason: str


class Pool:
    """A cap on how many of the rules given it execute at once, compared by identity."""

    __slots__ = ("size",)

    def __init__(self, size: int) -> None:
        self.size = size


class Recipe:
    """One executing recipe, with what the undeclared-path check and fac.add_inputs track of it.

    A task's commands and prints share Facere's own streams. A rule's are captured in `output`, in the order written, each chunk for stderr or else stdout, but for a command running `LIVE` and for everything after a `breakpoint()`, which sets `terminal_hold` to hold the terminal until the recipe ends, so the rest of its output shares Facere's streams as a task's does. Every path is keyed by calc_path_key, but `reported`, which keeps each reported path as normalize returns it, so two files differing only in case stay apart where the file system tells them apart. `tracked` holds the rule's inputs and outputs, `exempt` what its `str` parameters hold, and `output_keys` every output in the project. A recipe may open a shared module, but no command may name one, since what a command reads joins a fingerprint only as a declared input. `reported_names` holds the file name of every path reported outside `tracked`, dropped ones included. `virtual_inputs` and `virtual_outputs` map each fac.Virtual the rule declares to its engine key, `values` holds what fac.write set by engine key, with its digest, and `read_virtual_cb` returns a virtual input's value by engine key. `is_calling_store` holds while the recipe's thread calls a store's method, which the undeclared-path check exempts. `undeclared`, the first use the check rejected, fails the rule however the recipe treats the error, as does `misuse`, the first call a thread the recipe started made that only the recipe's own thread may.
    """

    __slots__ = (
        "console",
        "exempt",
        "is_calling_store",
        "is_task",
        "misuse",
        "order_only",
        "output",
        "output_keys",
        "read_virtual_cb",
        "reported",
        "reported_keys",
        "reported_names",
        "shared_modules",
        "terminal_hold",
        "tracked",
        "undeclared",
        "values",
        "virtual_inputs",
        "virtual_outputs",
        "written",
    )

    def __init__(
        self,
        is_task: bool,
        tracked: frozenset[str],
        order_only: frozenset[str],
        exempt: frozenset[str],
        shared_modules: frozenset[str],
        output_keys: Container[str],
        console: Console,
        virtual_inputs: Mapping[object, str],
        virtual_outputs: Mapping[object, str],
        read_virtual_cb: Callable[[str], object] | None,
    ) -> None:
        self.is_task = is_task
        self.tracked = tracked
        self.order_only = order_only
        self.exempt = exempt
        self.shared_modules = shared_modules
        self.output_keys = output_keys
        self.console = console
        self.virtual_inputs = virtual_inputs
        self.virtual_outputs = virtual_outputs
        self.read_virtual_cb = read_virtual_cb
        self.reported: set[str] = set()
        self.reported_keys: set[str] = set()
        self.reported_names: set[str] = set()
        self.written: set[str] = set()
        self.values: dict[str, tuple[object, str]] = {}
        self.is_calling_store = False
        self.undeclared: UndeclaredUse | None = None
        self.misuse: str | None = None
        self.output: list[tuple[bool, bytes | str]] = []
        self.terminal_hold: contextlib.ExitStack | None = None

    @property
    def shares_streams(self) -> bool:
        return self.is_task or self.terminal_hold is not None

    def report(self, path: str) -> None:
        """Keep `path`, as normalize returns it, as an input the recipe reported."""
        self.reported.add(path)
        self.reported_keys.add(calc_path_key(path))

    def report_name(self, path: str) -> None:
        """Keep the file name of `path`, a path the recipe reported, whether or not `path` itself is kept."""
        self.reported_names.add(calc_path_key(posixpath.basename(path)))

    def take_output(self) -> list[tuple[bool, bytes | str]]:
        """Return what the recipe wrote so far, and forget it."""
        output = list(self.output)
        self.output.clear()
        return output


class Settings:
    """What fac.env, fac.epoch, and fac.console set while the fac.py files loaded, each with where the first call setting it was: `env` and `env_locations` by variable, `epoch` else 0, and `consoles` and `console_locations` by FacPy.relative, the default for the commands of the rules that file defines, else AFTER."""

    __slots__ = (
        "console_locations",
        "consoles",
        "env",
        "env_locations",
        "epoch",
        "epoch_location",
    )

    def __init__(self) -> None:
        self.env: dict[str, str | None] = {}
        self.env_locations: dict[str, Location] = {}
        self.epoch = 0
        self.epoch_location: Location | None = None
        self.consoles: dict[str, Console] = {}
        self.console_locations: dict[str, Location] = {}


class _Threads(threading.local):
    """The recipe each thread executes, so rules executing at once never read one another's."""

    recipe: Recipe | None = None


class Context:
    """What one invocation shares.

    `fac_py` is the root's fac.py. `is_loading` holds while a fac.py executes, and `loading` is that one. `listings` is each directory's listing, once collection first walks the tree, and `file_systems` what each file system the invocation meets can vouch for, which the listings and the hash cache share. `exclusions` holds the parts of each pattern fac.exclude gave. `task` is the task executing, which executes alone, so any thread without a recipe of its own acts for it. `has_terminal` says whether Facere's stdin and stderr are both terminals, so a rule's command may run `LIVE`. `window_size` is the terminal's rows and columns where Facere's stderr is a terminal a rule's command may be given one like, else None. `output` is Facere's own streams while a build runs. `give_lock_cb` gives the output directory's lock on a task's request. `observed` gathers what the invocation observed where it is a cycle of a watch, else None. `timings` gathers where the invocation's time went where --timings asks, else None. `is_process_start` says whether the invocation started its process, as the command line does, so no code but Facere's own ran before it.
    """

    __slots__ = (
        "_executing",
        "_starters",
        "_starters_lock",
        "_threads",
        "commands",
        "declarations",
        "exclusions",
        "fac_py",
        "file_systems",
        "give_lock_cb",
        "groups",
        "has_terminal",
        "is_loading",
        "is_process_start",
        "is_quiet",
        "is_verbose",
        "listings",
        "loading",
        "observed",
        "out_dir",
        "output",
        "root",
        "settings",
        "task",
        "timings",
        "window_size",
    )

    def __init__(
        self,
        root: str,
        out_dir: str,
        fac_py: str,
        is_quiet: bool,
        is_verbose: bool,
        has_terminal: bool,
        commands: "Commands",
        is_process_start: bool,
        window_size: tuple[int, int] | None,
        observed: "Observed | None",
        timings: "Timings | None",
    ) -> None:
        self.root = root
        self.out_dir = out_dir
        self.fac_py = fac_py
        self.is_quiet = is_quiet
        self.is_verbose = is_verbose
        self.has_terminal = has_terminal
        self.commands = commands
        self.is_process_start = is_process_start
        self.window_size = window_size
        self.observed = observed
        self.timings = timings
        self.declarations: list[Declaration] = []
        self.groups: list[GroupDeclaration] = []
        self.settings = Settings()
        self.is_loading = False
        self.loading: FacPy | None = None
        self.listings: DirectoryListings | None = None
        self.file_systems = FileSystems()
        self.exclusions: list[tuple[str, ...]] = []
        self.task: Recipe | None = None
        self.output: Output | None = None
        self.give_lock_cb: Callable[[], None] | None = None
        self._threads = _Threads()
        self._starters_lock = threading.Lock()
        # Each thread a rule's recipe started, until that recipe ends, and each rule's recipe executing.
        self._starters: dict[threading.Thread, Recipe] = {}
        self._executing: list[Recipe] = []

    @property
    def state_dir(self) -> str:
        return calc_state_dir(self.out_dir)

    @property
    def state_path(self) -> str:
        return calc_state_path(self.out_dir)

    @property
    def pycache_dir(self) -> str:
        """The directory the bytecode of the project's own modules is cached under, relative to the root."""
        return posixpath.join(self.state_dir, _PYCACHE_DIR_NAME)

    def timing(self, phase: "Phase") -> contextlib.AbstractContextManager[None]:
        """Return a context that counts the block, on the main thread, as `phase` where --timings asks, else does nothing."""
        return _UNTIMED if self.timings is None else self.timings.timing(phase)

    def find_rule_recipe(self) -> Recipe | None:
        """Return the rule's recipe the calling thread executes, or None."""
        return self._threads.recipe

    def find_recipe(self) -> Recipe | None:
        """Return the recipe the calling thread acts for: its own, or else the executing task's."""
        return self._threads.recipe or self.task

    def get_rule_recipe(self, caller: str) -> Recipe:
        """Return the rule's recipe the calling thread executes, else note the misuse and raise RuntimeError, for `caller`, which works only there."""
        recipe = self._threads.recipe
        if recipe is None:
            self.note_misuse(caller)
            raise RuntimeError(
                f"{caller} works only in the recipe of a rule, on the recipe's own thread, since a task records nothing"
            )
        return recipe

    def note_misuse(self, caller: str) -> None:
        """Fail the rule whose recipe started the calling thread, if one did, for calling `caller`, which only a recipe's own thread may, so the rule fails though its recipe never sees what the call raised."""
        for starter in self._find_starters():
            if starter.misuse is None:
                starter.misuse = f"a thread its recipe started called {caller}, which in a rule works only on the recipe's own thread"

    def _find_starters(self) -> list[Recipe]:
        """Return the rule's recipe that started the calling thread, itself or through a thread it started. Before Python 3.12, which tells no thread's start, return every rule's recipe executing, since any of them may have."""
        with self._starters_lock:
            if sys.version_info < (3, 12):
                return list(self._executing)
            starter = self._starters.get(threading.current_thread())
            return [] if starter is None else [starter]

    def note_started(self, thread: threading.Thread) -> None:
        """Remember that the calling thread starts `thread`, where it executes a rule's recipe or such a recipe started it."""
        recipe = self._threads.recipe
        with self._starters_lock:
            recipe = recipe or self._starters.get(threading.current_thread())
            if recipe is not None:
                self._starters[thread] = recipe

    @contextlib.contextmanager
    def executing(self, recipe: Recipe) -> Generator[None]:
        """Execute `recipe` on the calling thread for the length of the block."""
        if recipe.is_task:
            self.task = recipe
        else:
            self._threads.recipe = recipe
            with self._starters_lock:
                self._executing.append(recipe)
        try:
            yield
        finally:
            if recipe.terminal_hold is not None:
                recipe.terminal_hold.close()
            self.task = None
            self._threads.recipe = None
            with self._starters_lock:
                for thread in [key for key, value in self._starters.items() if value is recipe]:
                    del self._starters[thread]
                self._executing[:] = [other for other in self._executing if other is not recipe]

    def forget_collection(self) -> None:
        """Drop what loading the fac.py files declared, before loading them again."""
        self.declarations.clear()
        self.groups.clear()
        self.settings = Settings()
        self.exclusions.clear()
        self.loading = None


_current: Context | None = None


def find_context() -> Context | None:
    return _current


def get_context(caller: str) -> Context:
    if _current is None:
        raise RuntimeError(f"{caller} works only while fac runs a fac.py")
    return _current


@contextlib.contextmanager
def activate(context: Context) -> Generator[None]:
    global _current
    previous = _current
    _current = context
    try:
        yield
    finally:
        _current = previous


def calc_state_path(out_dir: str) -> str:
    """Return the path of the state of the output directory `out_dir`, both relative to the root."""
    return posixpath.join(calc_state_dir(out_dir), _STATE_FILE_NAME)


def calc_state_dir(out_dir: str) -> str:
    """Return the directory holding the state of the output directory `out_dir`, both relative to the root."""
    return posixpath.normpath(posixpath.join(out_dir, STATE_DIR_NAME))


def holds_state(directory: str) -> bool:
    """Say whether `directory` holds Facere's state, as each output directory a build used does."""
    return os.path.isfile(os.path.join(directory, STATE_DIR_NAME, _STATE_FILE_NAME))


def is_under_root(path: str, root: str) -> bool:
    """Say whether the filesystem path `path` lies inside `root`, compared lexically, without resolving links or case."""
    return os.path.abspath(path).startswith(os.path.join(root, ""))


def is_outside_root(path: str) -> bool:
    """Say whether `path`, as normalize returns it, lies outside the root, compared lexically."""
    return os.path.isabs(path) or path == ".." or path.startswith("../")


def find_project_path(root: str, out_dir: str, path: str) -> str | None:
    """Return the filesystem path `path` as normalize returns it, where it lies under `root` and outside the output directory `out_dir`, else None. Hidden paths are left to the caller, which tells hidden files from hidden directories as it needs."""
    if not is_under_root(path, root):
        return None
    relative = normalize(path, root)
    return None if is_within(relative, out_dir) else relative


def is_hidden_name(name: str) -> bool:
    """Say whether the file or directory `name` is hidden, as a virtual environment's directory is."""
    return name.startswith(".")


def is_hidden(path: str) -> bool:
    """Say whether `path`, as normalize returns it, names a hidden file or directory or lies in a hidden directory."""
    return any(is_hidden_name(part) and part not in (".", "..") for part in path.split("/"))


def is_in_hidden_dir(path: str) -> bool:
    """Say whether `path`, as normalize returns it, lies in a hidden directory."""
    return any(is_hidden_name(part) for part in path.split("/")[:-1])


def is_within(path: str, directory: str) -> bool:
    """Say whether `path` is `directory` or lies inside it, both as normalize returns them."""
    return directory == "." or path == directory or path.startswith(f"{directory}/")


def calc_path_key(path: str) -> str:
    """Return what `path` compares by, without case, so Facere decides alike on every OS."""
    return path.casefold()


def iter_self_and_parents(path: str) -> Iterator[str]:
    """Yield `path`, as normalize returns it, then each directory holding it."""
    while path:
        yield path
        parent = posixpath.dirname(path)
        if parent == path:
            return
        path = parent


def is_within_any(key: str, directories: Container[str]) -> bool:
    """Say whether the path key `key` is one of `directories`, or lies inside one."""
    return any(path in directories for path in iter_self_and_parents(key))


def normalize(path: str, root: str) -> str:
    """Return `path` relative to `root` with `/`, or absolute where no relative path exists."""
    if not isinstance(path, str):
        raise TypeError(f"Facere paths are strings with /, not {type(path).__name__}")
    if not path:
        raise ValueError("a path is empty")
    if os.path.isabs(path):
        with contextlib.suppress(ValueError):
            path = os.path.relpath(path, root)
    return posixpath.normpath(path.replace(os.sep, "/"))

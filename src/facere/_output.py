"""What an invocation writes to its own streams while it builds: each rule's output whole, never mixed with another's."""

import contextlib
import sys
import threading
from collections.abc import Callable, Generator, Iterable
from typing import TextIO, cast

from facere._context import Context, Recipe

Chunk = tuple[bool, bytes | str]
"""A piece of output, for stderr or else stdout: bytes a command wrote, written unaltered, or text."""


class Output:
    """Facere's own streams, written by one thread at a time.

    While a rule's command running `LIVE` holds the terminal, everything else waits, and is written once the command ends.
    """

    def __init__(self, stdout: TextIO, stderr: TextIO, status_cb: Callable[[str], None]) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self._status_cb = status_cb
        self._lock = threading.Lock()
        self._holder_lock = threading.Lock()
        self._is_held = False
        self._waiting: list[Chunk] = []

    def write(self, chunks: Iterable[Chunk]) -> None:
        """Write `chunks` in order with nothing between them."""
        with self._lock:
            if self._is_held:
                self._waiting.extend(chunks)
            else:
                self._write(chunks)

    def show_status(self, text: str) -> None:
        """Show `text` on the status row, unless the terminal is held."""
        with self._lock:
            if not self._is_held:
                self._status_cb(text)

    @contextlib.contextmanager
    def hold_terminal(self, before: Iterable[Chunk], after: Iterable[Chunk]) -> Generator[None]:
        """Write `before`, then hold the terminal for the block, one holder at a time, while every other write waits, then write `after` and what waited."""
        with self._holder_lock:
            with self._lock:
                self._write(before)
                self._is_held = True
            try:
                yield
            finally:
                with self._lock:
                    self._is_held = False
                    waiting, self._waiting = self._waiting, []
                    self._write([*after, *waiting])

    def end_hold(self) -> None:
        """Write what waited and stop holding the terminal, for a holder an interrupt abandoned, such as a recipe waiting on its debugger."""
        with self._lock:
            self._is_held = False
            waiting, self._waiting = self._waiting, []
            self._write(waiting)

    def _write(self, chunks: Iterable[Chunk]) -> None:
        write_chunks(chunks, self._stdout, self._stderr)


def write_chunks(chunks: Iterable[Chunk], stdout: TextIO, stderr: TextIO) -> None:
    """Write each of `chunks` that holds anything to `stdout` or `stderr`, as write_data does."""
    for is_stderr, data in chunks:
        if data:
            write_data(stderr if is_stderr else stdout, data)


def write_data(stream: TextIO, data: bytes | str) -> None:
    """Write `data` to `stream` and flush it, bytes unaltered where the stream has a binary layer."""
    if isinstance(data, bytes):
        stream.flush()
        buffer = getattr(stream, "buffer", None)
        if buffer is not None:
            buffer.write(data)
            buffer.flush()
            return
        data = data.decode("utf-8", "replace")
    stream.write(data)
    stream.flush()


@contextlib.contextmanager
def capture_recipes(context: Context) -> Generator[tuple[TextIO, TextIO]]:
    """Keep what each rule's recipe writes to `sys.stdout` and `sys.stderr` from its own thread in that recipe's output, for the length of the block, and yield the two streams as they were.

    A task's writes pass through, as do those of any thread a recipe started, and a rule's once ensure_held_for_debugger holds the terminal for it.
    """
    stdout = cast("TextIO", sys.stdout)
    stderr = cast("TextIO", sys.stderr)
    sys.stdout = cast("TextIO", _RecipeText(stdout, False, context))
    sys.stderr = cast("TextIO", _RecipeText(stderr, True, context))
    try:
        yield stdout, stderr
    finally:
        sys.stdout, sys.stderr = stdout, stderr


def ensure_held_for_debugger(context: Context, recipe: Recipe) -> None:
    """Hold the terminal for the rule's `recipe` until it ends, first writing what it wrote so far, so a debugger's prompt reaches the terminal while the recipe waits on it, and its output keeps its order."""
    if recipe.terminal_hold is not None or context.output is None:
        return
    hold = contextlib.ExitStack()
    hold.enter_context(context.output.hold_terminal(recipe.take_output(), []))
    recipe.terminal_hold = hold


class _RecipeBytes:
    """Stands in for a standard stream's binary layer."""

    def __init__(self, stream: TextIO, is_stderr: bool, context: Context) -> None:
        self._stream = stream
        self._is_stderr = is_stderr
        self._context = context

    def write(self, data: bytes) -> int:
        recipe = self._context.find_rule_recipe()
        if recipe is None or recipe.shares_streams:
            self._stream.flush()
            return self._stream.buffer.write(data)
        recipe.output.append((self._is_stderr, bytes(data)))
        return len(data)

    def flush(self) -> None:
        self._stream.buffer.flush()

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream.buffer, name)


class _RecipeText:
    """Stands in for `sys.stdout` or `sys.stderr`."""

    def __init__(self, stream: TextIO, is_stderr: bool, context: Context) -> None:
        self._stream = stream
        self._is_stderr = is_stderr
        self._context = context
        if hasattr(stream, "buffer"):
            self.buffer = _RecipeBytes(stream, is_stderr, context)

    def write(self, text: str) -> int:
        recipe = self._context.find_rule_recipe()
        if recipe is None or recipe.shares_streams:
            return self._stream.write(text)
        recipe.output.append((self._is_stderr, text))
        return len(text)

    def flush(self) -> None:
        self._stream.flush()

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)

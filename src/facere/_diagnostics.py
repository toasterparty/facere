"""Facere's own errors, printed in the GNU `file:line:column: severity: message` format."""

import contextlib
import inspect
import os
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar

from facere._context import Location

_PACKAGE_DIR = os.path.dirname(__file__)

if TYPE_CHECKING:
    from typing_extensions import override
else:
    _F = TypeVar("_F", bound=Callable[..., object])

    def override(method: _F) -> _F:
        """Stand in for `typing.override`, which Python 3.11 lacks and which only marks the method."""
        return method


@dataclass(frozen=True, slots=True)
class Note:
    location: Location | None
    text: str


@dataclass(frozen=True, slots=True)
class Diagnostic:
    location: Location | None
    message: str
    notes: tuple[Note, ...] = ()


class FacereError(Exception):
    """An error Facere reports itself, whose diagnostics name the fac.py line involved where there is one, printed after `detail`, such as a traceback."""

    def __init__(self, *diagnostics: Diagnostic, detail: str = "") -> None:
        super().__init__(*diagnostics)
        self.diagnostics = diagnostics
        self.detail = detail

    @override
    def __str__(self) -> str:
        return "\n".join(format_error(self, os.getcwd()))


def format_error(error: FacereError, start_dir: str) -> list[str]:
    """Return the lines of `error`, with each path relative to `start_dir`."""
    lines = [error.detail.rstrip("\n")] if error.detail else []
    for diagnostic in error.diagnostics:
        lines.append(
            f"{_format_location(diagnostic.location, start_dir)}: error: {diagnostic.message}"
        )
        lines.extend(
            f"{_format_location(note.location, start_dir)}: note: {note.text}"
            for note in diagnostic.notes
        )
    return lines


def print_error(error: FacereError, start_dir: str) -> None:
    for line in format_error(error, start_dir):
        print(line, file=sys.stderr)


def print_warning(diagnostic: Diagnostic, start_dir: str) -> None:
    print(format_line(diagnostic, "warning", start_dir), file=sys.stderr)


def format_line(diagnostic: Diagnostic, severity: str, start_dir: str) -> str:
    """Return `diagnostic` alone, without its notes, as a line of the given `severity`."""
    location = _format_location(diagnostic.location, start_dir)
    return f"{location}: {severity}: {diagnostic.message}"


def _format_location(location: Location | None, start_dir: str) -> str:
    if location is None:
        return "fac"
    return f"{format_path(location.path, start_dir)}:{location.line}:{location.column}"


def format_entering(directory: str) -> str:
    """Return the line that says the paths in the output after it are relative to `directory`, as make prints it."""
    return f"fac: Entering directory '{os.path.abspath(directory)}'"


def format_leaving(directory: str) -> str:
    """Return the line that ends what format_entering began."""
    return f"fac: Leaving directory '{os.path.abspath(directory)}'"


def format_path(path: str, start_dir: str) -> str:
    """Return `path` relative to `start_dir` where a relative path exists, with `/` on every OS."""
    with contextlib.suppress(ValueError):
        path = os.path.relpath(path, start_dir)
    return path.replace(os.sep, "/")


def find_caller_locations(fac_py: str | None) -> tuple[Location, Location]:
    """Return where the innermost frame executing `fac_py` stands, else the caller of Facere's public function, paired with where that caller stands."""
    frame = sys._getframe(1)
    caller = None
    while frame is not None:
        if caller is None and os.path.dirname(frame.f_code.co_filename) != _PACKAGE_DIR:
            caller = frame
        if frame.f_code.co_filename == fac_py:
            break
        frame = frame.f_back
    assert caller is not None
    return _to_location(frame or caller), _to_location(caller)


def format_exception(error: BaseException) -> str:
    """Return the traceback of `error` less the frames of Facere's own code."""
    import traceback

    report = traceback.TracebackException.from_exception(error)
    report.stack = traceback.StackSummary.from_list(
        [frame for frame in report.stack if os.path.dirname(frame.filename) != _PACKAGE_DIR]
    )
    return "".join(report.format())


def _to_location(frame: types.FrameType) -> Location:
    info = inspect.getframeinfo(frame, context=0)
    column = (
        info.positions.col_offset if info.positions and info.positions.col_offset is not None else 0
    )
    return Location(info.filename, info.lineno, column + 1)

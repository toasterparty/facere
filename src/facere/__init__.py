"""Facere, a build tool configured in plain Python. A fac.py imports it as `import facere as fac`.

The user documentation ships as Markdown in this package's `doc/` directory, beside this file: read `doc/README.md` first, and follow its links in reading order. `fac --help` documents the command line.
"""

import time as _time

# Read before Facere's own imports, so --timings can tell the interpreter's start from them.
_STARTED = (_time.process_time(), _time.perf_counter())

from facere._api import (  # noqa: E402 - after _STARTED, which times these imports
    Args,
    Console,
    FileStore,
    Input,
    OrderOnly,
    Output,
    Scope,
    Store,
    Virtual,
    add_inputs,
    console,
    env,
    epoch,
    exclude,
    give_lock,
    group,
    here,
    minimum_version,
    out,
    pool,
    read,
    read_text,
    rule,
    scope,
    sources,
    task,
    write,
    write_text,
)
from facere._cli import main  # noqa: E402
from facere._command import capture, run  # noqa: E402

__all__ = [
    "Args",
    "Console",
    "FileStore",
    "Input",
    "OrderOnly",
    "Output",
    "Scope",
    "Store",
    "Virtual",
    "add_inputs",
    "capture",
    "console",
    "env",
    "epoch",
    "exclude",
    "give_lock",
    "group",
    "here",
    "main",
    "minimum_version",
    "out",
    "pool",
    "read",
    "read_text",
    "rule",
    "run",
    "scope",
    "sources",
    "task",
    "write",
    "write_text",
]

"""The signals that end an invocation early: a graceful stop, an interrupt, and a hangup, as one invocation receives them and as a watch sends them to its cycle."""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Generator
    from types import FrameType


class Signals:
    """What signals asked of the invocation: `is_stop_requested` once one asked for a graceful stop, and `is_hung_up` once the terminal closed."""

    def __init__(self) -> None:
        self.is_stop_requested = False
        self.is_hung_up = False

    def on_stop(self, signum: int, frame: FrameType | None) -> None:
        self.is_stop_requested = True

    def on_hangup(self, signum: int, frame: FrameType | None) -> None:
        self.is_hung_up = True
        raise KeyboardInterrupt

    def end_if_hung_up(self) -> None:
        """End the process by SIGHUP, as it would have ended but for on_hangup, where the terminal closed. Call it once everything is cleaned up."""
        if self.is_hung_up and sys.platform != "win32":
            signal.signal(signal.SIGHUP, signal.SIG_DFL)
            os.kill(os.getpid(), signal.SIGHUP)


@contextlib.contextmanager
def watch_signals() -> Generator[Signals]:
    """Yield what signals ask for the length of the block: a graceful stop on SIGTERM, or on Windows CTRL_BREAK_EVENT, and on SIGHUP an interrupt, as SIGINT raises.

    Only the main thread can watch signals, so on any other the block sees none.
    """
    signals = Signals()
    if threading.current_thread() is not threading.main_thread():
        yield signals
        return
    if sys.platform == "win32":
        handlers = {signal.SIGBREAK: signals.on_stop}
    else:
        handlers = {signal.SIGTERM: signals.on_stop, signal.SIGHUP: signals.on_hangup}
    saved = {signum: signal.signal(signum, handler) for signum, handler in handlers.items()}
    try:
        yield signals
    finally:
        for signum, handler in saved.items():
            signal.signal(signum, handler)


def enable_interrupts() -> None:
    """On Windows, let Ctrl-C interrupt this process, which a parent starting it in a process group of its own disables, as a watch starts each cycle so it can send CTRL_BREAK_EVENT to that cycle alone."""
    if sys.platform == "win32":
        import ctypes

        # Fails only without a console, where no Ctrl-C can arrive.
        ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(None, False)


def send_stop(process: subprocess.Popen[bytes]) -> None:
    """Ask `process`, an invocation, for a graceful stop."""
    if sys.platform == "win32":
        process.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        process.send_signal(signal.SIGTERM)


def send_interrupt(process: subprocess.Popen[bytes]) -> None:
    """Interrupt `process`, an invocation, or on Windows, where no Ctrl-C can be sent to one process, stop it."""
    if sys.platform == "win32":
        process.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        process.send_signal(signal.SIGINT)

"""The threads recipes execute on, and the main thread's wait on them, since only the main thread receives the signals that end a build early."""

import threading
from collections.abc import Callable

# A signal handler only sets a flag, since taking a lock inside one can deadlock, so the main thread wakes this often
# to read it. On Windows it also could not be interrupted while it waits.
_WAKE_S = 0.05


class Crew:
    """The threads that work for one batch, at most `calc_jobs()` of them at once, a count asked for only once a second thread is wanted."""

    def __init__(self, calc_jobs: Callable[[], int]) -> None:
        self._calc_jobs = calc_jobs
        self._jobs: int | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._started = 0
        self._ended = 0

    def try_add(self, work: Callable[[], None]) -> bool:
        """Start a thread calling `work`, which must raise nothing, or return False where as many as may run already do. Any thread may call it."""
        with self._lock:
            working = self._started - self._ended
            if working:
                if self._jobs is None:
                    self._jobs = self._calc_jobs()
                if working >= self._jobs:
                    return False
            self._started += 1
        try:
            # A daemon, so an interrupt ends the process though a recipe's own Python runs on.
            threading.Thread(target=self._run, args=(work,), daemon=True).start()
        except BaseException:
            # A thread counted that never ran would keep the wait from ever ending.
            with self._lock:
                self._started -= 1
            raise
        return True

    def wake(self) -> None:
        """End the main thread's current wait early."""
        self._wake.set()

    def wait(self, wake_cb: Callable[[], bool]) -> bool:
        """Wait on the main thread until every thread started has ended, calling `wake_cb` each time the wait wakes, and return whether they all ended before `wake_cb` returned False to give up on them."""
        while not self._has_ended():
            self._wake.wait(_WAKE_S)
            self._wake.clear()
            if not wake_cb():
                return self._has_ended()
        return True

    def _has_ended(self) -> bool:
        with self._lock:
            return self._ended == self._started

    def _run(self, work: Callable[[], None]) -> None:
        try:
            work()
        finally:
            with self._lock:
                self._ended += 1
            self._wake.set()

import os
import signal
import sys
import time

import facere as fac

# Writes its first argument, then waits for `go`, unless an interrupt kills it first.
WAIT_FOR_GO = """
import os, sys, time
with open(sys.argv[1], "w") as file:
    file.write(str(os.getpid()))
deadline = time.monotonic() + 30
while not os.path.exists("go"):
    assert time.monotonic() < deadline, "go never appeared"
    time.sleep(0.005)
"""


class Table(fac.FileStore):
    def read(self):
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


TABLE = Table(fac.out("table.txt"))
FIRST = fac.Virtual("a", store=TABLE)


def wait_for_stop():
    # Facere's handler runs only once its main thread wakes, while this worker would start `last` at once.
    handler = signal.getsignal(signal.SIGTERM)
    deadline = time.monotonic() + 30
    while not getattr(getattr(handler, "__self__", None), "is_stop_requested", False):
        assert time.monotonic() < deadline, "the stop never reached Facere"
        time.sleep(0.005)


@fac.rule(default=True)
def first(output: fac.Output[fac.Virtual] = FIRST):
    fac.write(output, "alpha")


@fac.rule(default=True)
def slow(source: fac.Input[fac.Virtual] = FIRST, listing: fac.Output = fac.out("listing.txt")):
    # Until `go` exists, the build is one the test ends with a signal.
    if not os.path.exists("go"):
        fac.run(sys.executable, "-c", WAIT_FOR_GO, fac.out("started"))
        wait_for_stop()
    fac.write_text(listing, fac.read(source))


@fac.rule(default=True)
def last(
    listing: fac.Input = fac.out("listing.txt"),
    output: fac.Output[fac.Virtual] = fac.Virtual("b", store=TABLE),
):
    fac.write(output, fac.read_text(listing))

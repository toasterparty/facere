import signal
import sys
import time

import facere as fac

SLEEP = "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"


def wait_for_stop():
    # Facere's handler runs only once its main thread wakes, while this worker would start `after` at once.
    handler = signal.getsignal(signal.SIGTERM)
    deadline = time.monotonic() + 30
    while not getattr(getattr(handler, "__self__", None), "is_stop_requested", False):
        assert time.monotonic() < deadline, "the stop never reached Facere"
        time.sleep(0.005)


@fac.rule
def slow(target: fac.Output = fac.out("slow.txt")):
    fac.write_text(fac.out("started"), "yes")
    wait_for_stop()
    fac.write_text(target, "slow")


@fac.rule(default=True)
def after(source: fac.Input = fac.out("slow.txt"), target: fac.Output = fac.out("after.txt")):
    fac.write_text(target, fac.read_text(source))


@fac.task
def serve():
    fac.run(sys.executable, "-c", SLEEP, fac.out("pid"))
    print("the command ended")


# Creates its second argument on SIGTERM, which tells that signal from the kill after the grace.
TRAP_SLEEP = (
    "import signal, sys; "
    "signal.signal(signal.SIGTERM, lambda *_: (open(sys.argv[2], 'w').close(), sys.exit())); "
    + SLEEP
)


@fac.task
def serve_captured():
    fac.capture(sys.executable, "-c", TRAP_SLEEP, fac.out("pid"), fac.out("terminated"))
    print("the command ended")

import threading

import facere as fac


class Signer:
    """A signature function holding a lock, which Facere can't hash."""

    def __init__(self):
        self.lock = threading.Lock()

    def __call__(self, key):
        return key


@fac.rule
def lock_key(
    source: fac.Input[fac.Virtual] = fac.Virtual(threading.Lock(), fingerprint=len),
    output: fac.Output = "build/a.txt",
):
    pass


@fac.rule
def locked_signer(
    source: fac.Input[fac.Virtual] = fac.Virtual("a", fingerprint=Signer()),
    output: fac.Output = "build/b.txt",
):
    pass

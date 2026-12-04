import json
import os
import threading
from collections.abc import Mapping

import facere as fac


def load(path):
    return json.loads(fac.read_text(path)) if os.path.exists(path) else {}


class Listed(Mapping[object, object]):
    """The values `held`, along with one under a list key, which no dict can hold."""

    def __init__(self, held):
        self.held = held

    def __getitem__(self, key):
        return "listed" if isinstance(key, list) else self.held[key]

    def __iter__(self):
        return iter([*self.held, ["listed"]])

    def __len__(self):
        return len(self.held) + 1


class Drifting:
    """Values kept as one JSON object in a file, under a stamp that never changes, so an edit to the file goes unseen. Its update gains an attribute Facere can't hash where the root holds `lock-update`, and its read returns a list key too where the root holds `list-read`."""

    def __init__(self, path):
        self.path = path

    def stamp(self):
        return "constant"

    def read(self, keys):
        held = load(self.path)
        return Listed(held) if os.path.exists("list-read") else held

    def update(self, changed):
        if os.path.exists("lock-update"):
            self.lock = threading.Lock()
        fac.write_text(self.path, json.dumps({**load(self.path), **changed}))


NOTE = fac.Virtual("a", store=Drifting("drifting.json"))


@fac.rule(default=True)
def note(output: fac.Output[fac.Virtual] = NOTE):
    fac.write(output, "alpha")


@fac.rule(default=True)
def echo(
    note: fac.Input[fac.Virtual] = NOTE,
    prefix: fac.Input = "prefix.txt",
    output: fac.Output = "build/echo.txt",
):
    fac.write_text(output, fac.read_text(prefix) + fac.read(note))

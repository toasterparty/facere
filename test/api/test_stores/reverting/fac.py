import json
import os

import facere as fac


def load(path):
    return json.loads(fac.read_text(path)) if os.path.exists(path) else {}


class Reverting:
    """Values kept as one JSON object in a file, stamped by the file's content. Where the root holds `revert`, its next read removes it and returns `b` for the value under `a`, as a store an outside process changed after Facere took its stamp, and changed back before the next invocation."""

    def __init__(self, path):
        self.path = path

    def stamp(self):
        return fac.read_text(self.path) if os.path.exists(self.path) else None

    def read(self, keys):
        held = load(self.path)
        if os.path.exists("revert"):
            os.remove("revert")
            return {**held, "a": "b"}
        return held

    def update(self, changed):
        fac.write_text(self.path, json.dumps({**load(self.path), **changed}))


NOTE = fac.Virtual("a", store=Reverting("reverting.json"))


@fac.rule(default=True)
def note(output: fac.Output[fac.Virtual] = NOTE):
    fac.write(output, "a")


@fac.rule(default=True)
def echo(
    note: fac.Input[fac.Virtual] = NOTE,
    prefix: fac.Input = "prefix.txt",
    output: fac.Output = "build/echo.txt",
):
    fac.write_text(output, fac.read_text(prefix) + fac.read(note))

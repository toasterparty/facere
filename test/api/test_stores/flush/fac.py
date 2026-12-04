import json
import os

import facere as fac


def note_call(call):
    with open("calls.txt", "a", encoding="utf-8") as calls:
        calls.write(f"{call}\n")


def load(path):
    return json.loads(fac.read_text(path)) if os.path.exists(path) else {}


class Log:
    """Values kept as one JSON object in a file, noting each method call in calls.txt. Its stamp never changes, and its update raises where the root holds `raise-update` and drops every value it is not given where it holds `drop-update`."""

    def __init__(self, path):
        self.path = path

    def stamp(self):
        note_call("log.stamp")
        return "constant"

    def read(self, keys):
        note_call("log.read")
        return load(self.path)

    def update(self, changed):
        note_call("log.update")
        if os.path.exists("raise-update"):
            raise RuntimeError("update refused")
        held = {} if os.path.exists("drop-update") else load(self.path)
        fac.write_text(self.path, json.dumps({**held, **changed}))


class Table(fac.FileStore):
    """One `key=text` line per row, noting each method call in calls.txt."""

    def read(self):
        note_call("table.read")
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        note_call("table.write")
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


LOG = Log("log.json")
TABLE = Table(fac.out("table.txt"))
NOTE_RULES = [
    {"output": fac.Virtual("a", store=LOG), "text": "alpha"},
    {"output": fac.Virtual("b", store=LOG), "text": "beta"},
]


@fac.rule(each=NOTE_RULES, default=True)
def note(output: fac.Output[fac.Virtual], text):
    fac.write(output, text)


@fac.rule(default=True)
def row(output: fac.Output[fac.Virtual] = fac.Virtual("a", store=TABLE)):
    fac.write(output, "first")


@fac.rule
def shout(table: fac.Input = fac.out("table.txt"), output: fac.Output = fac.out("shout.txt")):
    note_call("shout")
    fac.write_text(output, fac.read_text(table).upper())


@fac.rule
def broken(output: fac.Output[fac.Virtual] = fac.Virtual("c", store=LOG)):
    fac.write(output, "gamma")
    raise RuntimeError("broken")


@fac.rule
def pair(
    note: fac.Output[fac.Virtual] = fac.Virtual("p", store=LOG),
    row: fac.Output[fac.Virtual] = fac.Virtual("p", store=TABLE),
):
    fac.write(note, "pair")
    fac.write(row, "pair")


class Jammed(fac.FileStore):
    """A FileStore whose write always raises."""

    def read(self):
        return {}

    def write(self, rows):
        raise RuntimeError("jammed")


LEFT = Jammed(fac.out("left.txt"))
RIGHT = Jammed(fac.out("right.txt"))


@fac.rule
def left(output: fac.Output[fac.Virtual] = fac.Virtual("l", store=LEFT)):
    fac.write(output, "left")


@fac.rule
def right(output: fac.Output[fac.Virtual] = fac.Virtual("r", store=RIGHT)):
    fac.write(output, "right")


@fac.rule
def join(
    left: fac.Input = fac.out("left.txt"),
    right: fac.Input = fac.out("right.txt"),
    output: fac.Output = fac.out("join.txt"),
):
    fac.write_text(output, fac.read_text(left) + fac.read_text(right))

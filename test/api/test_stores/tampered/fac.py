import json
import os
import shutil

import facere as fac


class Table(fac.FileStore):
    """One `key=text` line per row."""

    def read(self):
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


class Notes:
    """Values kept as one JSON object in a file, whose stamp is the file's text. Its stamp raises where the root holds `jam` and gives none where it holds `unstamped`, and its update raises where it holds `break-update`."""

    def __init__(self, path):
        self.path = path

    def stamp(self):
        if os.path.exists("jam"):
            raise RuntimeError("jammed")
        if os.path.exists("unstamped") or not os.path.exists(self.path):
            return None
        return fac.read_text(self.path)

    def read(self, keys):
        return json.loads(fac.read_text(self.path)) if os.path.exists(self.path) else {}

    def update(self, changed):
        if os.path.exists("break-update"):
            raise RuntimeError("broken")
        fac.write_text(self.path, json.dumps({**self.read(changed), **changed}))


TABLE = Table(fac.out("table.txt"))
NOTES = Notes("notes.json")
ROW_RULES = [
    {"output": fac.Virtual("a", store=TABLE), "text": "alpha"},
    {"output": fac.Virtual("b", store=TABLE), "text": "beta"},
]
NOTE_RULES = [
    {"output": fac.Virtual("a", store=NOTES), "text": "alpha"},
    {"output": fac.Virtual("b", store=NOTES), "text": "beta"},
]


@fac.rule(each=ROW_RULES, default=True)
def row(output: fac.Output[fac.Virtual], text):
    fac.write(output, text)


@fac.rule(each=NOTE_RULES)
def note(output: fac.Output[fac.Virtual], text):
    fac.write(output, text)


@fac.rule
def fickle(
    switch: fac.Input = "switch.txt",
    output: fac.Output[fac.Virtual] = fac.Virtual("f", store=TABLE),
):
    if fac.read_text(switch) == "on":
        fac.write(output, "on")


@fac.rule
def fragile(
    source: fac.Input = "source.txt",
    output: fac.Output[fac.Virtual] = fac.Virtual("x", store=NOTES),
):
    fac.write(output, fac.read_text(source))


@fac.task
def tamper():
    fac.write_text(fac.out("table.txt"), "a=tampered\nb=beta\n")


@fac.task
def scribble():
    fac.write_text("notes.json", json.dumps({"a": "scribbled", "b": "beta"}))


@fac.task
def clean():
    shutil.rmtree(fac.out())


@fac.task
def jam():
    fac.write_text("jam", "")


@fac.task
def release():
    fac.give_lock()
    fac.write_text("released.txt", "")


@fac.task
def jam_and_release():
    fac.write_text("jam", "")
    fac.give_lock()
    fac.write_text("released.txt", "")

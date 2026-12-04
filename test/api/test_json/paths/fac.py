import json
import os

import facere as fac


class Rows(fac.FileStore):
    """One `key=text` line per row."""

    def read(self):
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


class Notes:
    """Values kept as one JSON object in a file outside the output directory."""

    def __init__(self, path):
        self.path = path

    def stamp(self):
        return fac.read_text(self.path) if os.path.exists(self.path) else None

    def read(self, keys):
        return json.loads(fac.read_text(self.path)) if os.path.exists(self.path) else {}

    def update(self, changed):
        fac.write_text(self.path, json.dumps({**self.read(changed), **changed}))


def read_version(key):
    return fac.read_text("version.txt")


ROWS = Rows(fac.out("rows.txt"))
NOTES = Notes("notes.json")


@fac.rule
def header(output: fac.Output = fac.out("gen.h")):
    fac.write_text(output, "")


@fac.rule
def compile(
    source: fac.Input = "src/a.c",
    header: fac.OrderOnly = fac.out("gen.h"),
    output: fac.Output = fac.out("a.o"),
):
    fac.add_inputs(["src/a.h"])
    fac.write_text(output, fac.read_text(source))


@fac.rule(each=[{"output": fac.Virtual(key, store=ROWS)} for key in ("a", "b")])
def row(output: fac.Output[fac.Virtual]):
    fac.write(output, "row")


@fac.rule
def note(
    output: fac.Output[fac.Virtual] = fac.Virtual("n", store=NOTES),
    log: fac.Output = fac.out("note.log"),
):
    fac.write(output, "note")
    fac.write_text(log, "note")


@fac.rule(default=True)
def count(
    row: fac.Input[fac.Virtual] = fac.Virtual("a", store=ROWS),
    note: fac.Input[fac.Virtual] = fac.Virtual("n", store=NOTES),
    version: fac.Input[fac.Virtual] = fac.Virtual("version", fingerprint=read_version),
    output: fac.Output = fac.out("count.txt"),
):
    fac.write_text(output, f"{fac.read(row)} {fac.read(note)}")


@fac.task
def deploy(artifact: fac.Input = fac.out("a.o"), manual: fac.Input = "src/a.c"):
    """Deploy the object.

    Prints where it went.
    """
    print("deployed", flush=True)

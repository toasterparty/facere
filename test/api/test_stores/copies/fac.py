import json
import os

import facere as fac


class Shelf:
    """Values kept as one JSON object in a file."""

    def __init__(self, path):
        self.path = path

    def stamp(self):
        return fac.read_text(self.path) if os.path.exists(self.path) else None

    def read(self, keys):
        return json.loads(fac.read_text(self.path)) if os.path.exists(self.path) else {}

    def update(self, changed):
        held = json.loads(fac.read_text(self.path)) if os.path.exists(self.path) else {}
        fac.write_text(self.path, json.dumps({**held, **changed}))


LETTERS = fac.Virtual("letters", store=Shelf("shelf.json"))


@fac.rule
def letters(output: fac.Output[fac.Virtual] = LETTERS):
    written = ["b", "a"]
    fac.write(output, written)
    written.append("c")


@fac.rule
def sorted_letters(
    letters: fac.Input[fac.Virtual] = LETTERS, listing: fac.Output = "build/sorted.txt"
):
    read = fac.read(letters)
    read.sort()
    fac.write_text(listing, ",".join(read))

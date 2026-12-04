import os

import facere as fac


class Rows(fac.FileStore):
    """One `key=text` line per row."""

    def read(self):
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


ROWS = Rows(fac.out("data/rows.txt"))


@fac.rule
def row(output: fac.Output[fac.Virtual] = fac.Virtual("a", store=ROWS)):
    fac.write(output, "alpha")


@fac.rule
def generate(directory: fac.Output = fac.out("data/gen")):
    os.makedirs(directory, exist_ok=True)
    fac.write_text(os.path.join(directory, "x.c"), "int x;")


@fac.rule
def stamp(path: fac.Output = fac.out("stamp.txt")):
    fac.write_text(path, "stamp")


@fac.rule
def page(path: fac.Output = "site/index.html"):
    fac.write_text(path, "page")


@fac.task
def check():
    print("check", flush=True)

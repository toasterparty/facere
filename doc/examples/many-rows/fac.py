"""The rules of `many-files`, fifteen hundred that go stale independently, each writing one row of a single output file instead of a file of its own. A recipe only hands Facere its row, so a build writes the file once rather than 1500 times. It needs nothing but Python."""

import argparse
import os
import shutil

import facere as fac

ROW_COUNT = 1500
# A missing table means every revision is 0.
TABLE = "table.txt"


def read_revisions(table):
    if not os.path.exists(table):
        return [0] * ROW_COUNT
    return [int(line) for line in fac.read_text(table).split()]


# A store kept in one file, giving the file's format as a `read` and a `write`.
class Rows(fac.FileStore):
    """One `NNNN text` line per row."""

    def read(self):
        rows = {}
        for line in fac.read_text(self.path).splitlines():
            row, _, text = line.partition(" ")
            rows[int(row)] = text
        return rows

    # Change the line format and all 1500 rules execute, since a store's code joins the fingerprint
    # of every rule writing to it.
    def write(self, rows):
        fac.write_text(self.path, "".join(f"{row:04d} {text}\n" for row, text in rows.items()))


# With nothing stale, a build costs one stat of this file and reads no row. Edit line `0007` and
# only its rule executes, since that virtual output no longer matches its recorded digest, and the
# write restores the line. Delete the file and every rule executes, since a missing file holds no
# virtual outputs.
ROWS = Rows(fac.out("rows.txt"))
# Each rule's virtual output is its row.
ROW_RULES = [
    {"output": fac.Virtual(row, store=ROWS), "revision": revision}
    for row, revision in enumerate(read_revisions(TABLE))
]


@fac.rule(each=ROW_RULES, default=True)
def row(output: fac.Output[fac.Virtual], revision: int):
    fac.write(output, f"revision {revision}")


# `fac invalidate -- --count 750` executes the first 750 rules, and `write` rewrites the other
# lines unchanged. Editing this task executes no rule, since a store's fingerprint holds its class's
# code, never its whole module.
@fac.task
def invalidate(args: fac.Args, table: str = TABLE):
    """Raise the revision of the first --count rows in the table, all of them by default, so their rules go stale."""
    parser = argparse.ArgumentParser(prog="fac invalidate --")
    parser.add_argument("--count", type=int, default=ROW_COUNT)
    count = parser.parse_args(args).count
    revisions = read_revisions(table)
    for index in range(min(count, len(revisions))):
        revisions[index] += 1
    fac.write_text(table, "".join(f"{revision}\n" for revision in revisions))


# Deleting `build/` forgets every record, so the next `fac` executes every rule, and the table
# stays.
@fac.task
def clean():
    if os.path.exists(fac.out()):
        shutil.rmtree(fac.out())

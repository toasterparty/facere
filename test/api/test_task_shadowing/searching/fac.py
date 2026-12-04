import os

import facere as fac


@fac.rule
def compile_(source: fac.Input = "a.txt", obj: fac.Output = fac.out("a.o")):
    for header in ("local/x.h", "include/x.h"):
        if os.path.isfile(header):
            fac.add_inputs([header])
            fac.write_text(obj, fac.read_text(source) + fac.read_text(header))
            return


@fac.rule
def other(source: fac.Input = "b.txt", obj: fac.Output = fac.out("b.o")):
    fac.write_text(obj, fac.read_text(source))


@fac.task
def add_header():
    os.makedirs("local", exist_ok=True)
    with open("local/x.h", "w", encoding="utf-8") as file:
        file.write("local")

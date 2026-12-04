import sys

import facere as fac


@fac.rule
def compile(source: fac.Input = "src/a.c", output: fac.Output = fac.out("a.o")):
    fac.add_inputs(["src/a.h"])
    fac.run(sys.executable, ["-c", "pass"])
    fac.write_text(output, fac.read_text(source))


@fac.rule(always=True)
def stamp(output: fac.Output = fac.out("stamp.txt")):
    fac.write_text(output, "stamp")


@fac.task
def show():
    fac.run(sys.executable, ["-c", "pass"])

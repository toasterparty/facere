import helper

import facere as fac


@fac.rule
def first(target: fac.Output = fac.out("a.txt")):
    fac.write_text(target, helper.TEXT)


@fac.rule
def second(source: fac.Input = fac.out("a.txt"), target: fac.Output = fac.out("b.txt")):
    fac.write_text(target, fac.read_text(source))


@fac.task(default=True)
def show(source: fac.Input = fac.out("b.txt")):
    print(fac.read_text(source))

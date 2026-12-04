import os

import facere as fac

fac.group("ordered", "a", "show", "b")


@fac.rule
def a(path: fac.Output = fac.out("a.txt")):
    fac.write_text(path, "a")


@fac.task
def show():
    a_exists = os.path.exists(fac.out("a.txt"))
    b_exists = os.path.exists(fac.out("b.txt"))
    print(f"a: {a_exists}, b: {b_exists}", flush=True)


@fac.rule
def b(path: fac.Output = fac.out("b.txt")):
    fac.write_text(path, "b")

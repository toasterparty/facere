import facere as fac

fac.group("a", "b")
fac.group("b", "x", "a")
fac.group("c", "x", "nope")


@fac.rule
def x(path: fac.Output = fac.out("x.txt")):
    fac.write_text(path, "x")

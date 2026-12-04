import facere as fac

fac.group("both", "y", "fac.py::test")


@fac.rule
def y(path: fac.Output = fac.out("y.txt")):
    fac.write_text(path, "y")

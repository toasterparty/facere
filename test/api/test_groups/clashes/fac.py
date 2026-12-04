import facere as fac

fac.group("x", "y")
fac.group("release", "y")
fac.group("ci", "y")
fac.group("ci", "x")


@fac.rule
def x(path: fac.Output = fac.out("x.txt")):
    fac.write_text(path, "x")


@fac.rule(each=[{"scope": fac.scope("release")}])
def y(scope: fac.Scope, path: fac.Output = fac.out("y.txt")):
    fac.write_text(path, "y")

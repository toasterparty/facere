import facere as fac

fac.scope("release", default=True).group("ci", "x")


@fac.rule(each=[{"scope": fac.scope("release")}])
def x(scope: fac.Scope, path: fac.Output = fac.out("x.txt")):
    fac.write_text(path, "x")

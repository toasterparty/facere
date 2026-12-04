import facere as fac


@fac.rule
def x(path: fac.Output = fac.out("my-lib/x.txt")):
    fac.write_text(path, "x")


@fac.rule(each=[{"scope": fac.scope("release", out="my-lib/release")}])
def y(scope: fac.Scope, path: fac.Output = fac.out("my-lib/release/y.txt")):
    fac.write_text(path, "y")

import facere as fac


@fac.rule(each=[{"scope": "release"}])
def cc(scope: fac.Scope, obj: fac.Output = fac.out("a.o")):
    pass


@fac.rule
def link(
    first: fac.Scope = fac.scope("debug"),
    second: fac.Scope = fac.scope("release"),
    program: fac.Output = fac.out("app"),
):
    pass

import facere as fac


@fac.rule(each=[{"scope": fac.scope("release")}])
def cc(scope: fac.Scope, obj: fac.Output = fac.out("a.o")):
    pass


@fac.rule
def release(target: fac.Output = fac.out("release.txt")):
    pass


@fac.task(each=[{}, {}])
def test():
    pass

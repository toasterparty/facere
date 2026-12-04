import facere as fac

CC_RULES = [
    {"scope": fac.scope("server").scope("release"), "obj": fac.out("a.o")},
    {"scope": fac.scope("server", default=True).scope("release"), "obj": fac.out("b.o")},
]


@fac.rule(each=CC_RULES)
def cc(scope: fac.Scope, obj: fac.Output):
    pass


@fac.rule
def server(target: fac.Output = fac.out("server.txt")):
    pass

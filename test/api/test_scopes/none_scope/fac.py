import facere as fac

CC_RULES = [
    {"scope": None, "obj": fac.out("a.o")},
    {"scope": fac.scope("release"), "obj": fac.out("release/a.o")},
]


@fac.rule(each=CC_RULES)
def cc(scope: fac.Scope | None, obj: fac.Output):
    fac.write_text(obj, repr(scope))

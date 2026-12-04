import facere as fac

CC_RULES = [{"scope": fac.scope("alpha", out=None), "obj": fac.out("a.o")}]


@fac.rule(each=CC_RULES)
def cc(scope: fac.Scope, obj: fac.Output):
    fac.write_text(obj, "a")

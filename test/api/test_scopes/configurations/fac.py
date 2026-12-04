import facere as fac

CC_RULES = [
    {"scope": scope, "source": source, "obj": scope.out(source, ".o")}
    for scope in [fac.scope("debug"), fac.scope("release")]
    for source in ["src/a.c", "src/b.c"]
]


@fac.rule(each=CC_RULES)
def cc(scope: fac.Scope, source: fac.Input, obj: fac.Output):
    fac.write_text(obj, f"{scope!r} {fac.read_text(source)}")

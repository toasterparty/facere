import facere as fac

CONFIGURATIONS = [fac.scope("debug", out="tools/debug"), fac.scope("release", out="tools/release")]


@fac.rule
def gen(path: fac.Output = fac.out("tools/gen.txt")):
    fac.write_text(path, "gen")


@fac.rule(each=[{"scope": scope, "path": scope.out("cc.txt")} for scope in CONFIGURATIONS])
def cc(scope: fac.Scope, path: fac.Output):
    fac.write_text(path, "cc")


@fac.task
def check():
    print("tools.check", flush=True)

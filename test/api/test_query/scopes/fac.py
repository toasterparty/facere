import os

import facere as fac

CONFIGURATIONS = [fac.scope("debug"), fac.scope("release", default=True)]
OPS = fac.scope("ops", out=None)

fac.group("ci", "lib.test", "*.release")


@fac.rule(each=[{"scope": scope, "path": scope.out("app.txt")} for scope in CONFIGURATIONS])
def app(scope: fac.Scope, path: fac.Output):
    fac.write_text(path, "app")


@fac.rule(each=[{"path": fac.out("one.txt")}, {"path": fac.out("two.txt")}])
def page(path: fac.Output):
    fac.write_text(path, "page")


@fac.task(each=[{"scope": OPS}], default=True)
def first(scope: fac.Scope):
    print(f"first: {os.path.exists(fac.out('mid.txt'))}", flush=True)


@fac.rule(each=[{"scope": OPS}], default=True)
def mid(scope: fac.Scope, path: fac.Output = fac.out("mid.txt")):
    fac.write_text(path, "mid")


@fac.task(each=[{"scope": OPS}], default=True)
def second(scope: fac.Scope):
    print(f"second: {os.path.exists(fac.out('mid.txt'))}", flush=True)

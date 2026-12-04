import facere as fac

CONFIGURATIONS = [fac.scope("debug"), fac.scope("release")]


@fac.rule(
    each=[{"scope": scope, "path": scope.out(fac.here("app.txt"))} for scope in CONFIGURATIONS]
)
def app(scope: fac.Scope, path: fac.Output):
    fac.write_text(path, "server")

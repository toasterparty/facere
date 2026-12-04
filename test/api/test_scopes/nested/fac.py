import facere as fac

SERVER = fac.scope("server")
SERVER_RELEASE = SERVER.scope("release")
SCOPES = [
    SERVER_RELEASE,
    fac.scope("client", out=None).scope("release"),
    SERVER.scope("fast", out="rel"),
]
WRITE_RULES = [{"scope": scope, "target": scope.out("a.txt")} for scope in SCOPES]


@fac.rule(each=WRITE_RULES)
def write(scope: fac.Scope, target: fac.Output):
    fac.write_text(target, repr(scope))


@fac.rule
def keep(target: fac.Output = SERVER_RELEASE.out("build/server/release/kept.txt")):
    fac.write_text(target, "kept")

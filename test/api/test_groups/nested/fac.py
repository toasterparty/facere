import facere as fac

DEBUG = fac.scope("debug")
RELEASE = fac.scope("release")

RELEASE.group("ci", "release.app", "test", default=True)
RELEASE.group("cross", "debug.app")
fac.group("everything", "release.ci", "debug")
fac.group("twice", "test", "release.ci")


@fac.rule(each=[{"scope": scope, "path": scope.out("app.txt")} for scope in (DEBUG, RELEASE)])
def app(scope: fac.Scope, path: fac.Output):
    fac.write_text(path, "app")


@fac.task
def test():
    print("test", flush=True)

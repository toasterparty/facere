import facere as fac

SERVICES = ["web", "db"]
SERVICE_TASKS = [{"scope": fac.scope(name, out=None), "service": name} for name in SERVICES]


@fac.task(each=SERVICE_TASKS)
def start(scope: fac.Scope, service):
    print(f"start {service} in {scope!r}")

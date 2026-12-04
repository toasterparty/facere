import facere as fac


@fac.task(each=[{"service": "web"}, {"service": "db"}])
def start(service):
    print(f"start {service}")

import facere as fac

fac.group("check", "test", "fac.py::x")


@fac.task
def test():
    print("lib test", flush=True)

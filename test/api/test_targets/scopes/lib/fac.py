import facere as fac


@fac.rule(default=True)
def a(path: fac.Output = fac.out("lib/a.txt")):
    fac.write_text(path, "a")


@fac.rule
def b(path: fac.Output = fac.out("lib/b.txt")):
    fac.write_text(path, "b")


@fac.task
def test():
    print("lib.test", flush=True)

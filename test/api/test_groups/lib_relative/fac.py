import facere as fac


@fac.task
def test():
    print("root test", flush=True)


@fac.rule
def x(path: fac.Output = fac.out("x.txt")):
    fac.write_text(path, "x")

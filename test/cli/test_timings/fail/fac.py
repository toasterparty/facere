import facere as fac


@fac.rule(default=True)
def broken(target: fac.Output = fac.out("a.txt")):
    raise RuntimeError("broken on purpose")

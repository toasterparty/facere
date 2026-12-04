import facere as fac


@fac.rule
def x(target: fac.Output = fac.out("x.txt")):
    fac.write_text(target, "old")

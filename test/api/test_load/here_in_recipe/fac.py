import facere as fac


@fac.rule
def locate(target: fac.Output = fac.out("a.txt")):
    fac.write_text(target, fac.here("a.c"))

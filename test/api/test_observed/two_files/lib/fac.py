import facere as fac


@fac.rule
def obj(source: fac.Input = fac.here("a.c"), target: fac.Output = fac.out(fac.here("a.o"))):
    fac.write_text(target, fac.read_text(source).upper())


@fac.task
def test():
    print("lib tests")

import facere as fac


@fac.rule
def lib(target: fac.Output = fac.out("lib.txt")):
    fac.write_text(target, "lib")

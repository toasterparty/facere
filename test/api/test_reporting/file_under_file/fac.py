import facere as fac


@fac.task
def file():
    fac.write_text(fac.out("x"), "")


@fac.rule
def nested(target: fac.Output = fac.out("x/y")):
    open(target, "w").close()

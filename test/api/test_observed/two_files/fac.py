import facere as fac


@fac.rule
def page(source: fac.Input = "page.txt", target: fac.Output = fac.out("page.txt")):
    fac.write_text(target, fac.read_text(source))


@fac.task
def test():
    print("root tests")

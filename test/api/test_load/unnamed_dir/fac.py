import facere as fac


@fac.rule
def page(target: fac.Output = fac.out("page.txt")):
    fac.write_text(target, "page")

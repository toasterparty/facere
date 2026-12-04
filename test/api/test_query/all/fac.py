import facere as fac

fac.group("all", "*.debug", "*.release", default=True)


@fac.rule
def docs(path: fac.Output = fac.out("docs.txt")):
    fac.write_text(path, "docs")

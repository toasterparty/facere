import facere as fac


@fac.rule
def a(source: fac.Input = "a.txt", output: fac.Output = fac.out("a.txt")):
    fac.write_text(output, fac.read_text(source))


@fac.rule
def b(source: fac.Input = fac.out("a.txt"), output: fac.Output = fac.out("b.txt")):
    fac.write_text(output, fac.read_text(source))


@fac.rule
def c(source: fac.Input = fac.out("b.txt"), output: fac.Output = fac.out("c.txt")):
    fac.write_text(output, fac.read_text(source))


@fac.rule
def other(output: fac.Output = fac.out("other.txt")):
    fac.write_text(output, "other")


@fac.task
def ship(package: fac.Input = fac.out("c.txt")):
    print("shipped")

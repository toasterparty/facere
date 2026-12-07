import facere as fac


@fac.rule(default=True)
def copy_a(source: fac.Input = "a.txt", target: fac.Output = fac.out("a.txt")):
    with open(source, encoding="utf-8") as file:
        text = file.read()
    with open(target, "w", encoding="utf-8") as file:
        file.write(text)


@fac.rule(default=True)
def copy_b(source: fac.Input = "b.txt", target: fac.Output = fac.out("b.txt")):
    with open(source, encoding="utf-8") as file:
        text = file.read()
    with open(target, "w", encoding="utf-8") as file:
        file.write(text)

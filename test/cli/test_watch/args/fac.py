import facere as fac


@fac.task
def echo(words: fac.Args, source: fac.Input = "source.txt"):
    with open(fac.out("echo.txt"), "w", encoding="utf-8") as file:
        file.write(fac.read_text(source) + " ".join(words))

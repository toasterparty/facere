import facere as fac


@fac.rule
def join(
    sources: list[fac.Input] = fac.sources("src/*.txt"), joined: fac.Output = fac.out("joined.txt")
):
    fac.write_text(joined, "".join(fac.read_text(source) for source in sources))


@fac.rule
def copy(source: fac.Input = "other.txt", copied: fac.Output = fac.out("other.txt")):
    fac.write_text(copied, fac.read_text(source))

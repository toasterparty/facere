import facere as fac

fac.exclude("vendor", "**/node_modules")


@fac.rule
def listing(
    target: fac.Output = fac.out("listing.txt"),
    sources: list[fac.Input] = fac.sources("vendor/*.c"),
):
    fac.write_text(target, "\n".join(sources))

import facere as fac


# Stands in for a tool that rewrites its own input, as a formatter run in place does.
@fac.rule
def tidy(source: fac.Input = "a.txt", copied: fac.Output = fac.out("a.txt")):
    text = fac.read_text(source)
    fac.write_text(source, text)
    fac.write_text(copied, text)

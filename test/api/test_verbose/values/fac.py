import facere as fac

fac.epoch(1)
fac.env(LEVEL="1")

SOURCE = "a.c"
CFLAGS = ["-O2"]
DEFINES = ["-DA"]
MODE = "fast"


@fac.rule
def compile(
    source: fac.Input = SOURCE,
    obj: fac.Output = fac.out("a.o"),
    cflags: list[str] = CFLAGS,
    defines: list[str] = DEFINES,
):
    fac.write_text(obj, f"{MODE} {cflags} {defines} {fac.read_text(source)}")

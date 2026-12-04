import os

import facere as fac

SEARCH = [fac.out("gen"), "include"]


@fac.rule
def compile_(
    source: fac.Input = "main.c", search: list[str] = SEARCH, obj: fac.Output = fac.out("main.o")
):
    # Stands in for a compiler finding config.h on its include path.
    candidates = [f"{folder}/config.h" for folder in search]
    found = next(path for path in candidates if os.path.exists(path))
    fac.add_inputs([found])
    fac.write_text(obj, fac.read_text(source) + fac.read_text(found))


# More rules.

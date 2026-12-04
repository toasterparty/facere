import os

import facere as fac


@fac.rule
def stamp(path: fac.Output = "stamp.txt"):
    fac.write_text(path, "stamp")


@fac.rule
def generate(path: fac.Output = "gen"):
    os.makedirs(path, exist_ok=True)
    fac.write_text(os.path.join(path, "a.txt"), "a")

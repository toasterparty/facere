import os

import facere as fac


@fac.rule
def generate(directory: fac.Output = fac.out("gen")):
    os.makedirs(directory, exist_ok=True)


@fac.rule
def extra(path: fac.Output = fac.out("gen/extra.c")):
    fac.write_text(path, "int extra;")


@fac.rule
def assets(directory: fac.Output = fac.out("assets")):
    os.makedirs(directory, exist_ok=True)


@fac.rule
def icon(path: fac.Output = fac.out("assets/img/icon.txt")):
    fac.write_text(path, "icon")


@fac.rule
def bundle(
    directory: fac.Output = fac.out("bundle"), index: fac.Output = fac.out("bundle/index.txt")
):
    fac.write_text(index, "index")

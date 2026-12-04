import facere as fac

PAGES: list[str] = []


@fac.rule(each=[{"page": page, "path": f"build/{page}.txt"} for page in PAGES])
def pages(page: str, path: fac.Output):
    fac.write_text(path, page)


@fac.rule
def real(path: fac.Output = fac.out("real.txt")):
    fac.write_text(path, "real")

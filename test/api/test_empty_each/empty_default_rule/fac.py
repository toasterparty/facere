import facere as fac

PAGES: list[str] = []


@fac.rule(each=[{"page": page, "path": f"build/{page}.txt"} for page in PAGES], default=True)
def pages(page: str, path: fac.Output):
    fac.write_text(path, page)

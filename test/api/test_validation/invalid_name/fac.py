import facere as fac


@fac.task(name="a.b")
def dotted():
    pass


@fac.task(name="x y")
def spaced():
    pass


@fac.task(name=3)  # ty: ignore[invalid-argument-type]
def numbered():
    pass

import vendor.fac  # noqa: F401 - the import is what this project tests

import facere as fac

fac.exclude("vendor")


@fac.task(default=True)
def nothing():
    pass

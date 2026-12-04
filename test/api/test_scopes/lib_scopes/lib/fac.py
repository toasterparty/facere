from tools.build import RELEASE

import facere as fac


@fac.rule
def cc(scope: fac.Scope = RELEASE, obj: fac.Output = RELEASE.out(fac.here("a.o"))):
    fac.write_text(obj, "lib")

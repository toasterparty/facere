import helper

import facere as fac


@fac.rule(default=True)
def copy(target: fac.Output = fac.out("a.txt")):
    fac.write_text(target, helper.TEXT)

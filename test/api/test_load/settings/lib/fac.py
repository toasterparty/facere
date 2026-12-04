import sys

import facere as fac

fac.console(fac.Console.ON_FAILURE)


@fac.rule
def quiet(target: fac.Output = fac.out("quiet.txt")):
    fac.run(sys.executable, "-c", "print('quiet')")
    fac.write_text(target, "quiet")

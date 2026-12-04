import sys

import facere as fac


@fac.rule
def loud(target: fac.Output = fac.out("loud.txt")):
    fac.run(sys.executable, "-c", "print('loud')")
    fac.write_text(target, "loud")

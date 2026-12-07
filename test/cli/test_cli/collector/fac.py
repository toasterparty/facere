import gc

import facere as fac


@fac.rule(default=True)
def collector(report: fac.Output = fac.out("collector.txt")):
    fac.write_text(report, f"enabled {gc.isenabled()}")

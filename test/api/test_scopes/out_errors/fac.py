import facere as fac

RELEASE = fac.scope("server").scope("release")
OTHER = RELEASE.out("build/other/x")

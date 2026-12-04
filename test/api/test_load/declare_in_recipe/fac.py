import facere as fac


@fac.task
def declare():
    def late():
        pass

    fac.task(late)

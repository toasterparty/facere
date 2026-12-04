import facere as fac


@fac.rule
def top(path: fac.Output = fac.out("top.txt")):
    fac.write_text(path, "top")


@fac.task
def hello():
    print("hello", flush=True)

import facere as fac


@fac.task
def write_sub():
    text = fac.read_text("sub/fac.py")
    fac.write_text("sub/fac.py", text.replace('"old"', '"new"'))

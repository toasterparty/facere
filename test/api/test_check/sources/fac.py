import threading

import facere as fac


def version(tool):
    """Sign `tool` by the text of its .version file, noting each call in calls.txt."""
    # Facere calls a signature on a worker thread, never the one that watches for signals.
    assert threading.current_thread() is not threading.main_thread()
    with open("calls.txt", "a", encoding="utf-8") as calls:
        calls.write(f"{tool}\n")
    return fac.read_text(f"{tool}.version")


CC = fac.Virtual("cc", fingerprint=version)


@fac.rule(each=[{"unit": unit, "output": fac.out(f"{unit}.o")} for unit in ("a", "b")])
def compile_(unit, output: fac.Output, compiler: fac.Input[fac.Virtual] = CC):
    fac.write_text(output, f"{unit} by {compiler.key}")

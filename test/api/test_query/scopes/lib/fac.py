import facere as fac


@fac.rule(default=True)
def a(path: fac.Output = fac.out("lib/a.txt")):
    """Write a.

    Only this first line lists.
    """
    fac.write_text(path, "a")


@fac.rule
def b(path: fac.Output = fac.out("lib/b.txt")):
    fac.write_text(path, "b")


@fac.task
def test(args: fac.Args):
    """Run the tests."""
    print("lib.test", flush=True)

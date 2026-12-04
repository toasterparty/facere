import facere as fac

BAD_CALLS = [["a.b", "x"], ["ci"], ["ci", ""], ["ci", "PORT=1"]]

for args in BAD_CALLS:
    try:
        fac.group(*args)
    except ValueError as error:
        print(f"ValueError: {error}", flush=True)

try:
    fac.group("ci", "x", default="yes")  # ty: ignore[invalid-argument-type]
except TypeError as error:
    print(f"TypeError: {error}", flush=True)


@fac.task
def late():
    try:
        fac.group("ci", "late")
    except RuntimeError as error:
        print(f"RuntimeError: {error}", flush=True)

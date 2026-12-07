import builtins
import types

import facere as fac

# The interpreter's own __import__ is a built-in function, and any hook replacing it is not.
IS_IMPORT_HOOKED = not isinstance(builtins.__import__, types.BuiltinFunctionType)


@fac.task(default=True)
def report():
    print(f"import hooked: {IS_IMPORT_HOOKED}")

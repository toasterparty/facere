"""The text a recipe's syntax tree is hashed as, which every fingerprint is taken over."""

import ast
from pathlib import Path

import facere
from facere._hash import _dump

# Syntax every supported Python parses, touching each kind of field: None, empty lists, contexts other than Load, and constants of each type.
_SAMPLE = '''
import os.path as p
from . import x

@decorate(1, key=b"k")
async def f(a, /, b: int = 2, *args: str, c=None, **kwargs) -> complex:
    """Doc."""
    global g
    async with lock as held, other:
        async for item in items:
            await item
    y = [i * 2 for i in range(3) if i] or {k: v for k, v in d.items()} or {*s} or (z := 1j)
    del y[1:2:3], q.attr
    x, *rest = 1.5, ..., None, True, "s", f"{a!r:>{b}}"
    try:
        pass
    except* ValueError as error:
        raise RuntimeError from error
    finally:
        return lambda m, n=0: m if n else -m

class C(Base, metaclass=Meta):
    def g(self):
        nonlocal_ = 1
        match self:
            case [1, *others] | {"k": _, **more} if others:
                pass
            case Point(x=0, y=yy) as point:
                assert point, "msg"
            case _:
                yield from ()
'''


def _iter_trees() -> list[ast.Module]:
    paths = sorted(Path(facere.__file__).parent.glob("*.py"))
    return [ast.parse(_SAMPLE), *(ast.parse(path.read_bytes(), str(path)) for path in paths)]


def test_a_syntax_tree_is_hashed_as_ast_dump_gives_it_without_positions() -> None:
    for tree in _iter_trees():
        functions = (
            inner
            for inner in ast.walk(tree)
            if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef)
        )
        for node in (tree, *functions):
            assert _dump(node) == ast.dump(node, include_attributes=False)

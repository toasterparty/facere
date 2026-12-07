"""The base of Facere's immutable classes, which are plain classes rather than dataclasses, since defining a dataclass costs every invocation about 1 ms at import."""

from facere._diagnostics import override


class Frozen:
    """A slotted class whose `__init__` sets each attribute once with `object.__setattr__`, after which assigning or deleting one raises AttributeError. Copying and pickling still work."""

    __slots__ = ()

    @override
    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"cannot assign to {type(self).__name__}.{name}")

    @override
    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"cannot delete {type(self).__name__}.{name}")

    def __setstate__(self, state: tuple[None, dict[str, object]]) -> None:
        # The state object.__getstate__ gives a slotted instance, which copy and pickle would set back with setattr.
        for name, value in state[1].items():
            object.__setattr__(self, name, value)

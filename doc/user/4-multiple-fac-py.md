# Multiple `fac.py` files

`fac` loads the root's `fac.py`, which can build a whole tree, and *(0.4)* every other `fac.py` under the root into the same graph. Parts built and versioned apart can each keep a `fac.py` of their own.

## Sharing code

Put settings and helper functions a `fac.py` shares with other modules in an ordinary Python module under its root, and import it. Every `fac.py` under the root imports it by its path from the root:

```python
from tools.settings import BASE_URL
```

*(0.2)* A shared module's constants join the fingerprint of each rule whose recipe reads them, as the `fac.py`'s own do, so a changed constant executes just those rules. *(0.4)* Its functions and classes join none, as with helpers in the `fac.py`, so after editing one, raise [the epoch](./2-fac-py.md#when-a-rule-executes). *(0.4)* Importing a `fac.py` fails, since Facere loads each one itself.

## Separate projects

A directory the root's `fac.py` passes to `fac.exclude` *(0.4)* may hold a project of its own, with its own rules and its own `build/`. Run it from anywhere with `-C`:

```
$ fac -C lib
Finished in 16ms. No work to do. 1 output up to date.
```

A task in the root can drive it, running the same Facere that runs the root:

```python
@fac.task(default=True)
def everything():
    fac.run(sys.executable, "-m", "facere", "-C", "lib")
```

The two graphs stay apart, so a root rule cannot order itself after a rule in `lib/`. Where it must, give both rules to one `fac.py`.

## One graph

*(0.4)* The root's `fac.py` loads first, followed by every other `fac.py` under the root outside hidden directories and the output directory, each directory before those inside it and in name order, all joining one graph:

- Paths in every `fac.py` stay relative to the root, so a path means the same file in a declaration, a shared module, and a recipe. `fac.here("a.c")` converts a path relative to the `fac.py`'s own directory, so `lib/fac.py` writes it for `lib/a.c`. It works only in a `fac.py` while it loads.
- Names are dotted by directory, so `fac lib.test` reaches `test` in `lib/fac.py`, and a name defined in the root's `fac.py` can't also be a directory's. A directory's name alone builds its defaults, else every rule in it, so `default=True` in `lib/fac.py` marks what `fac lib` builds, while a bare `fac` builds the root's defaults. A directory whose name holds a character other than a letter, a digit, `_`, or `-`, such as `my.lib`, gives no name, so its rules are reached by their outputs' paths, by a bare `fac` that builds every rule, and by the `fac.py`'s path and `::`, as in `fac my.lib/fac.py::x`, which is how a failure names them.
- `fac.exclude("vendor", "**/node_modules")` in the root's `fac.py` keeps a directory and everything in it out of the walk, such as a vendored dependency shipping a `fac.py` of its own. `*` matches within one part of a path and `**` any number of parts, while a pattern holding `?`, `[`, `]`, or `\` fails, so it matches alike on every OS. `fac.sources` still lists an excluded directory's files.
- `fac.epoch` works only in the root's `fac.py`, and `fac.env` sets a variable for the whole project from any `fac.py`, while `fac.console` sets the default for the rules its own file defines.
- *(planned)* `@fac.override` lets a `fac.py` adjust how the rules reading files under its own directory are built, such as one component's optimization flags, with no edit outside that directory.

[<- Parameterization](./3-parameterization.md) | [Virtual outputs ->](./5-virtual-outputs.md)

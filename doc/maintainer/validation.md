# Validation

Which checks a change needs before it is done, and what CI checks that a local run does not.

## Every change

Run `fac format`, then `fac test`. `fac format` fixes formatting and what ruff can fix by itself. `fac test` lints first, with ruff and with ty for both Linux and Windows, then runs pytest under xdist, all in about 20 seconds. It skips the tests marked `long`.

- Arguments after `--` go to pytest, so `fac test -- test/api -k staleness` narrows a run. Lint still runs first. While iterating on one test, `uv run --locked pytest <path>` skips it.
- Run `fac` from a shell without `.venv` activated, for the reason [Development](./development.md) gives.
- Ruff also formats the Python code blocks in the Markdown under `doc/`, so a doc-only change still needs `fac test`. The tests check every relative link in the docs, the user docs' reading order, and that `doc/examples/my-site` matches its getting-started page.
- A test that guards a bug proves nothing until it has failed: undo the fix, or break the code it guards, and see it fail before restoring the code.

## By what the change touches

| The change touches | Also run | Because |
| ------------------ | -------- | ------- |
| What decides a rule is stale: the engine, the build, records, hashing | `fac test -- --long`, which takes minutes | It adds the [oracle](./oracle.md)'s shards on new seeds and the engine's longer property runs, which catch staleness bugs the default run misses |
| The root `fac.py` | `uvx facere==<MINIMUM_FACERE> test` | CI runs the root `fac.py` on the oldest release it claims to support, and the installed `fac` is usually newer |
| Packaging: `pyproject.toml`, which files ship, the version | `fac ci`, then `fac test -- --sdist` | `fac ci` checks the wheel reports its version, and `--sdist` runs the tests from an unpacked sdist, which holds only what ships |
| `release.py` or the release tasks | `fac build_release -- Patch`, then `fac test -- --sdist` | `build_release` commits and tags only in a scratch clone of `HEAD`, writing nothing outside `build/`, so it rehearses a release without publishing one. It refuses any branch but `main` and `hotfix/*` |
| A Windows-only path, or processes, signals, and the console | `fac test` on Windows | [Windows](./windows.md) behaves differently enough that Linux passing says little |
| Something only another Python version has | `UV_PYTHON=3.11 fac test` | CI tests the oldest and newest supported Python, as [uv](./uv.md) explains |
| The no-op path's speed | `fac bench -- --base HEAD` | [Performance](./design/performance.md) explains why only a comparison in one sitting is meaningful |
| New code paths | `fac coverage` | It runs serially, so it takes minutes, and lists the lines no test reaches |

## What only CI checks

A pull request must pass `fac ci` on Linux and Windows, each with the oldest and newest supported Python, all on the release `MINIMUM_FACERE` names. It must also pass a release rehearsal on Linux. A local `fac test` covers one platform, one Python, and the installed release, so check a change that depends on any of the others with its row above, or CI is the first to catch it.

A further job runs `fac ci` on the latest release. It cannot block a merge, so a broken release cannot block the release that fixes it, and its failure is worth reading before the next release.

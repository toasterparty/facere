# Performance

Two benchmarks, the C project and 10000 rules each writing one virtual output to a single `FileStore`, measure Facere against the [requirements](../requirements.md)' 300 ms budget for an invocation with nothing stale. The budget is a target the reports are read against, never a check: as a rule, no integration test compares a time against a budget, which serves as a framing device that shows whether the work is on track. Shared runners are also noisier than the N100 the budget was measured on.

So the CI benchmarks are report-only. A job on Linux runs both no-ops, and a job on Windows times a full build and a no-op of the C project, since slower process creation and antivirus scanning of new files could dominate there, both under Python 3.11. Each prints, from `--timings --json`, the build's time and the median of 10 no-ops for every phase, then the no-ops' median and fastest totals, so a regression names the phase that grew. A job fails only where a benchmark itself fails: Facere crashes, a build fails, or a no-op executes anything. Neither job is in `ci-pass` or runs in a release.

The parts, measured on an Intel N100 under Python 3.11, total about 100 ms before the project's own code. The last column names the `--timings` phases each part shows in:

| Part | Cost | Phases |
|---|---|---|
| Interpreter start | 14 ms | `start` |
| Facere's imports, `sqlite3`, `ast`, `dataclasses`, and `typing` among them, with `json`, `subprocess`, and `tomllib` deferred until an invocation needs them | 32 ms | `import` |
| Listing the tree, a stat per directory against its cached listing | under 1 ms | `walk` |
| Executing the `fac.py` files, defining and validating 1000 rules, globbing the cached listings | 3 ms, plus the project's own code | `load`, `define`, `validate` |
| Hashing syntax trees and values | 6 ms | `parse`, `fingerprint` |
| Reading the state | 3 ms | `state` |
| 7000 stats against the hash cache, outputs included | 22 ms | `hash` |
| 1000 fingerprints, 30 added inputs each | 17 ms | `records`, `decide` |

The phases `arguments`, `enter`, `lock`, `execute`, `commit`, `damage`, and `rest` have no part of their own. The audit hook and the argument check cost nothing here, since they act only while a recipe executes, and the shadowing check for added inputs runs only when the listing shows new files. Most of the rest is interpreter startup, imports, and system calls, which compiling Facere's core would not speed up, so a compiled CPython extension waits for a profile of the benchmark to name a hot path. Check `python -X importtime -m facere --list` against the import budget before splitting a module.

The projects' generator is a shared module, `tools/benchmark_projects.py`, which the root `fac.py`'s rule imports and declares as an input, so editing it regenerates the projects. The rule outputs each project as one directory output, and each timed invocation uses `-C` into it with `--out` outside it, since writing inside the generator's directory output would fail the end-of-invocation damage check.

## Measuring

`fac bench_report` prints the CI benchmarks' tables on this tree's code, and `fac bench_report -- --only c` the C project's alone. `fac bench` times the C project's no-op on this tree's code, and `fac bench -- --base HEAD` also times a commit's code with an output directory of its own, alternating the two trees run by run, since the machine's load drifts by about 2 ms between sittings and only a comparison in one sitting shows a smaller change. Both pass the arguments after `--` to `tools/benchmark.py`, such as `--runs`.

- `cProfile` inflates every C call, a lock's `__enter__` above all, so a profile diff points at a function but its milliseconds are not real. Time phases with `perf_counter` wrappers instead.
- A no-op imports nothing it does not use, so a module only a recipe or an error needs is imported inside the function that needs it. On Python 3.15, `traceback` costs 3.5 ms, and `py_compile` imports it, while `subprocess` with `shutil` costs 3 ms. Check with `python -c "import sys, facere; print('traceback' in sys.modules)"`.
- Defining a dataclass costs 0.5 to 1.3 ms at import, and importing `dataclasses` 0.6 to 0.8 ms more, so Facere defines none: an immutable class is a named tuple where tuple behavior cannot reach a user, else a subclass of `Frozen`, and a test fails a no-op that imports `dataclasses`. A named tuple costs 0.1 to 0.2 ms, an enum 0.05 ms, and a slotted plain class 3 us.
- `-X importtime` attributes a garbage collection pass to whichever module is loading, so a 3 ms self time on a small module is noise. Time the module's code under `gc.disable()` instead.
- The hash cache's trusted path takes no lock, relying on single dict operations being atomic, which free-threaded CPython keeps. Taking the lock there cost 2 ms over 7000 files.
- The cyclic garbage collector's passes over a large project find next to no garbage, yet cost the 10000-rule `FileStore` no-op about 130 ms. So where the command line started the process, collection pauses the collector once the `fac.py` files are loaded and freezes what the process holds as it ends, and the invocation thaws it as it ends, so interpreter shutdown still finalizes the project. Count the collector's share with `gc.callbacks`, and judge a change to it by the children's CPU time, which counts shutdown: freezing again around the state's read cut `state` by 10 ms and the CPU time by nothing.
- A dict keyed by an enum member pays a Python call per lookup, `Enum.__hash__`, so a loop over every rule keys by something else.

## Open risks

- **Module-level code**, such as a probe of a tool's `--version`, counts against the budget, where a rule recording it would not.
- **Large directory outputs** cost one stat per file on every invocation. A `FileStore` costs one stat for any number of virtual outputs.
- **Remote stores** cost one `stamp` request per no-op, or a full `read` for a store with no stamp, which counts against the project's budget, not Facere's, and an invocation that writes to one costs one more `stamp` request at its end, or a `read` where the stamp moved or the store has none.

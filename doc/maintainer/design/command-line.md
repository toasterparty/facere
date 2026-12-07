# Command line

| Usage | Effect |
|---|---|
| `fac [TARGET...] [-- ARG...]` | Build the targets, in the order given, passing every `ARG` to each task they reach that takes `fac.Args`, which at least one must when an `ARG` is given. With no targets, the defaults of the root's scope, as [Names](./names.md) defines them, so a subdirectory's `default=True` never narrows it, and `--` is an error. With no default in the root's scope, every rule and no task, the subdirectories' included, which for a project with no rules succeeds, doing nothing |
| `-C DIR` | Run as if started in `DIR`, which becomes the root, framing the invocation's output with `fac: Entering directory` and `fac: Leaving directory` lines |
| `-j N`, `--jobs N` | Parallel jobs, or `auto`, the default, for all usable CPUs |
| `-k`, `--keep-going` | Continue past failures |
| `-q`, `--quiet` | Run every command a rule runs that is not `LIVE` as `fac.Console.ON_FAILURE`, hiding its output when it succeeds. A project wanting that by default sets it in its `fac.py` instead |
| `-v`, `--verbose` | Print each command as it runs, and for each rule that executes, name why: `code`, `values`, `inputs`, `added-inputs`, `outputs`, `always`, or `first-run`, one word each since `--json` reports them as values, with what changed, such as `cflags`. The line reads `fac: <label> executes: <word>[ <detail>]`, first in the rule's output, and a task prints none. A rule without a record is `first-run`, unless its last execution was left unrecorded because inputs changed during it, which `inputs` names with `which changed while its recipe last executed`, or a new file dropped its record, which `added-inputs` names. `code` covers the recipe's syntax trees, the module constants and closure variables it reads, and the code of each store it writes to, and names nothing. Where the code held, `values` names each parameter whose argument changed, in parameter order, then `env`, `epoch`, or `python` for a project setting that did, as in `values cflags, epoch` |
| `--check [TARGET...]` | Validate collection, confirm that every source exists, and print each stale rule with its reason, then each rule that may execute once a stale rule upstream of it does, naming those stale rules. Executes no recipe, and exits non-zero only on an error. It is the build's own engine session, answering each stale rule as failed without executing it, so it decides exactly what a build would, and the rules downstream of a stale one are not checked but listed after their nearest stale ancestors: checking them would need the stale rule's new outputs, and calling them current could contradict the build. A task among the targets reaches the rules it inputs. It saves only the hash cache, less each file it found new in a directory output, so the next build finds the state as the check found it, new files still new. An input missing at check time, such as a virtual source whose signature fails, prints as an error and exits 1 |
| `--list [TARGET...]` | Rules, tasks, and groups with their docstrings and defaults, or what each target resolves to. Collection validates the whole tree first, so `fac --list` checks a fresh clone without executing a recipe. One line per name, in definition order, then the groups: the name, `(default)`, `(N rules)` where several rules share it, then the docstring's first line, while a group lists its targets after `=`. A task taking `fac.Args` shows as `NAME -- ARGS`, with its docstring saying what they mean. With targets, a block per target lists each definition it resolves to, a rule with its first output. One line per name keeps the rows of each `each=` from flooding the list |
| `--inputs TARGET...`, `--outputs TARGET...` | Print the absolute path of every input, or every output, of the targets' rules and tasks, one per line, in target order, each once, at its first position. Inputs are those the rules declare, input and order-only, plus those their last execution reported. A `FileStore`'s path prints once for all its virtual outputs, and for a virtual input it holds, while virtual outputs and inputs of other stores, and virtual sources, print nothing. A task prints the inputs it declares, so a script can tell what it reads, and no outputs, since it has none. Builds nothing and executes no recipe, so a script builds first: `fac app && "$(fac --outputs app)"`. It fails on a target that resolves to nothing |
| `--json` | With `--list`, `--check`, or `--timings`, emit JSON instead of text, as [below](#json). With any other mode it is an error |
| `--timings` | Before the closing line, print to stderr where the invocation's time went, with `--json` as one line of JSON, since stdout belongs to the build's commands. Its phases, timed on the main thread, each less those nested in it, sum to the whole: `start`, the interpreter's start as CPU time before Facere's first import, since no portable clock reads when a process was created; `import`, Facere's own; `arguments`; `enter`, the root's working directory and import caches; `lock`; collection as `walk`, `load` with each `fac.py`'s execution and the slowest imports it starts, `parse`, `define`, `validate`, and `fingerprint`; the check as `state`, `records`, `hash`, with the paths stat'd and files hashed on any thread, and `decide`; `execute`, the main thread's wait on recipes; `commit`; `damage`; and `rest`. Then each rule's and task's duration, and the critical path, the longest chain by duration along declared edges through what each batch executed. A failed or interrupted invocation reports what it reached, each `--watch` cycle reports its own, and an in-process `fac.main` leaves out `start` and `import`. With `--inputs` or `--outputs`, `--json` formats the timings alone |
| `--lock-timeout SECONDS` | Fail instead of waiting longer than `SECONDS` for another invocation on the same output directory, where `0` fails at once. Without it, Facere waits as long as it takes |
| `--out DIR` | Output directory, relative to the root, inside it or not, default `build` |
| `--watch` | Build the targets, then build them again on each change to what the last build read, until interrupted, as [watch mode](./watch.md) designs. Every other flag, and every `ARG`, reaches each build |
| `--docs` | Print the directory holding the running Facere's docs |
| `--python` | Print the interpreter Facere runs on, for an editor reading `fac.py` files |
| `--version` | Print Facere's version |

`fac --help` is the only user documentation of the flags a release supports, so this table may run ahead of it. A mode flag takes no operand, so `fac --check app` and `fac app --check` are the same by construction. `--list`, `--check`, `--inputs`, and `--outputs` contradict one another, so any two together fail. Each builds nothing, so with `--watch`, or with arguments after `--`, it fails too, while `-j`, `-k`, `-q`, and `-v` are accepted and change nothing, so a script can add a query flag to a build's command line as it stands. A query's closing line drops `No work to do`, reading `Finished in <elapsed>.`, with `N rules stale` for `--check` where any are, then the outputs up to date. With every configuration in one graph, `fac '*.debug' '*.release'` builds two in one parallel batch, and `fac build/` builds every one. `--out` moves the whole output directory, for a CI job that wants its own.

On a POSIX terminal, Facere sets the scroll region to every row but the last and draws `[position/total] label` there with save-cursor and restore-cursor, so commands keep writing straight to the terminal and see it unwrapped. The position counts every rule and task reached, executed or not, against the number reachable from the targets. SIGWINCH redraws the row, and it is erased however the invocation ends, a graceful stop and SIGHUP included, before the closing line. A command that takes over the whole screen, or a multiplexer that drops lines scrolled out of a partial region from its scrollback, can spoil the row. Windows has no row until its console is switched to VT processing.

## Exit statuses

| Status | Outcome |
|---|---|
| `0` | Success |
| `1` | A recipe failed, a store's method raised, or a damage check or a store's round-trip check failed, each the project's own code or files |
| `2` | Facere could not start the build: bad arguments, an error in a `fac.py`, or a target that resolves to nothing |
| `3` | `--lock-timeout` expired, which a caller with a deadline retries, unlike a broken definition |
| `4` | Facere itself raised, a bug, printed with its traceback, so it is never taken for a failed recipe |
| `130` | An interrupt, as a shell reports a process that `SIGINT` killed |
| `143` | A graceful stop, on every OS, so a supervisor tells a child it stopped from one that failed |

Every other status is reserved, since a status cannot be split once a caller branches on it. A task's command status is not passed through, and `--check` exits `0` with stale rules, which `--json` reports. Either can gain a flag later.

## Contract

A caller may parse:

- the exit status
- each line `--inputs` and `--outputs` print
- the documented keys of `--json` from `--list` and `--check`
- diagnostics, as `<location>: <severity>: <text>`, where the location is `path:line:column` or `fac` and the severity is `error`, `warning`, or `note`
- the `fac: Entering directory` and `fac: Leaving directory` lines, and watch mode's `fac: <file> modified` and `fac: N files modified` lines and `fac: watching for changes` line
- the closing line's first word, `Finished`, `Failed`, `Stopped`, or `Interrupted`, which every invocation that parsed its arguments ends on, `Failed` for each status from `1` to `4`

Everything else may change in any release: the text of any message, the rest of the closing line, the status row, `--list` and `--check` as text, `-v`, and all of `--timings`, JSON included, since its phases are Facere's internals.

## JSON

`--list` and `--check` print one object, `{"root": "/abs", "out": "build", "records": [...]}`, so keys can be added beside the records, with every other path relative to the root. Each record holds:

- `id`, the target string that builds exactly that record and works on the command line: an output path for a rule, the dotted name for a task, `page[about]` for a virtual output, since a name such as `page` covers every page
- `name`, `kind` (`rule` or `task`), `doc`, and `default`
- `location` as `{"file", "line", "column"}`, so a script parses no prose
- `inputs`, each with its kind, `input`, `order-only`, or `added`, since they go stale differently, and `outputs`, each virtual output with its store and key. A key is any hashable value, so it prints as its `repr` beside the `id`
- for `--check`, `stale`, a list of `{"reason", "detail"}` whose `reason` is one of the `-v` reasons, and `after`, the ids of the stale rules upstream whose execution would make the record's rule execute

The records come in definition order, one per rule, each `each=` row its own, and one per task: every definition for `--list`, those the targets resolve to for `--list TARGET...`, each once, and for `--check` every rule reached, a current one with `stale` and `after` empty. A rule's `id` is its first output as messages show it, a path where it has one. Each input and output takes the shape of its kind rather than one shape with nullable fields:

- a file input is `{"kind", "path"}`, `added` coming from the rule's last record
- a virtual input is `{"kind": "input", "store", "key"}`, `store` the store's name as messages show it
- a virtual source is `{"kind": "input", "fingerprint", "key"}`, `fingerprint` the signature function's qualified name
- a file output is `{"path"}`, and a virtual output `{"id", "store", "key"}`

`fac --help` names only the top-level keys, and [Script against Facere](../../user/6-debugging.md#script-against-facere) in the user docs documents every record key and shape.

A consumer ignores unknown keys and unknown `kind` and `reason` values, which makes adding them no break.

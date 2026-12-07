# Debugging and tracing

## See what ran

`-v` *(0.2)* prints each command as one string before it runs, after `fac.run` has flattened its arguments, so you can paste it into a shell:

```
$ fac -v
fac: rule 'sitemap' (build/pages/sitemap.txt) executes: inputs tools/sitemap.py
/usr/bin/python3 tools/sitemap.py https://example.com/ index.html about.html
Finished in 59ms. Executed 1 rule.
```

`-v` leaves out `cwd=`, `env=`, and redirections, so print those from the recipe where they matter.

*(0.4)* Before a rule's commands, `-v` names why it executes, in one word, then what changed:

| Word | The rule executes because |
| --- | --- |
| `first-run` | it has never succeeded, or Facere's state was deleted |
| `code` | its recipe changed, or a module constant it reads, or the code of a store it writes to |
| `values` | the argument of a parameter changed, as named, such as `values cflags`, or the variables `fac.env` sets (`env`), the epoch (`epoch`), or the Python minor version (`python`) |
| `inputs` | an input it declares changed, as named. After `which changed while its recipe last executed`, that input changed while the rule last executed, so its result was never recorded |
| `added-inputs` | a file its recipe reported reading changed, or a new file has the same name as one, which may shadow it on a search path |
| `outputs` | one of its outputs changed since it last executed |
| `always` | it is marked `always=True` |

## Read a failure

A failed command prints first, followed by its unaltered output, then the rule, at its line in `fac.py`:

```
fac: command exited with status 1: /usr/bin/python3 tools/sitemap.py https://example.com/ index.html about.html
sitemap.py: no base URL given
fac.py:60:2: error: rule 'sitemap' (build/pages/sitemap.txt) failed
```

A Python exception in a recipe prints its traceback in place of the command. *(0.4)* The invocation then ends on a line starting with `Failed`, after the rules already executing finish, and no other rule starts. `fac -k` instead keeps building everything that does not depend on what failed, printing each failure as it happens. A mistake in the `fac.py` itself, such as two rules outputting one path, a dependency cycle, or an unannotated path, fails before any recipe executes, naming the lines involved.

## Step through a recipe

Recipes are ordinary Python running inside `fac`, so `print` and `breakpoint()` work in them. Adding one changes the recipe's code, so the rule executes once more. *(0.4)* A rule's prints appear once it finishes, but from `breakpoint()` on its recipe holds the terminal until it returns, as a command running `fac.Console.LIVE` does: what it printed so far appears first, the debugger prompts at once, and other rules keep executing while their output waits. A task prints as it runs, so `breakpoint()` works there too. A `print` at module level runs on every invocation, as the file loads.

## Work out why a rule did or did not execute

*(0.4)* `fac --list` prints every rule, task, and group with the first line of its docstring, and `fac --list TARGET...` what each target builds, executing nothing, so it also checks that every `fac.py` loads. *(0.4)* `fac -v` names why each rule executes, as [above](#see-what-ran). *(0.4)* `fac --check` prints each rule a build would execute, with the word `-v` would name, then each rule that may execute once those do, executing nothing. Where they leave it open:

| Symptom | Look at |
| --- | --- |
| A rule never executes after a change | Whether the changed thing is declared. [Hidden inputs](./7-best-practices.md#hidden-inputs) lists what stays out of every fingerprint |
| A rule executes on every invocation | A module-level value that differs per run, such as the time or a `list` built from a `set`. *(0.4)* A tool that changes its own input, or writes a file outside the output directory that its recipe reports: from the second such execution `fac` warns that the rule `stays stale`, naming the file. *(0.4)* `fac -v` names what changed each time |
| A rule executes once more after a build | *(0.4)* An input saved while its recipe executed, or a tool that installed files it then read, as `uvx` does on its first run. `fac -v` names that input |
| Everything downstream executes | An output whose bytes differ on every execution, as [identical outputs](./7-best-practices.md#identical-outputs) describes |
| A rule fails on a fresh clone only | An input some other rule's recipe leaves behind undeclared, or a rule output read while `fac.py` loads |

To execute one rule again, delete its output, or delete the output directory to execute them all. Facere keeps its state there, so losing it costs only rebuilds.

## Script against Facere

*(0.4)* A script, an editor, or a CI job can rely on these across releases, while the rest of what `fac` prints may change, the text of each message and `--list` and `--check` as text included:

- The exit status, which `fac --help` lists. `--check` exits `0` though rules are stale, which its JSON reports.
- The closing line's first word: `Finished`, `Failed`, `Stopped`, or `Interrupted`. Every invocation that parsed its arguments ends on one, `Failed` for each status from `1` to `4`.
- Diagnostics, each `<location>: <severity>: <text>`, where the location is `path:line:column` or `fac` and the severity is `error`, `warning`, or `note`.
- Each line `fac --inputs TARGET...` and `fac --outputs TARGET...` print: one absolute path, in target order, each once. They build nothing, so build first, as in `fac app && "$(fac --outputs app)"`.
- The `fac: Entering directory` and `fac: Leaving directory` lines of `-C`, and watch mode's `fac: <file> modified`, `fac: N files modified`, and `fac: watching for changes` lines.
- The keys of `fac --list --json` and `fac --check --json`, below.

With `--json`, `--list` and `--check` print one object on one line. After adding `pages/contact.txt` to the site of [Getting started](./1-getting-started.md), the sitemap's page names change:

```
$ fac --check --json sitemap | python3 -m json.tool
{
    "root": "/tmp/my-site",
    "out": "build",
    "records": [
        {
            "id": "build/pages/sitemap.txt",
            "name": "sitemap",
            "kind": "rule",
            "doc": null,
            "default": false,
            "location": {
                "file": "fac.py",
                "line": 65,
                "column": 2
            },
            "inputs": [
                {
                    "kind": "input",
                    "path": "tools/sitemap.py"
                }
            ],
            "outputs": [
                {
                    "path": "build/pages/sitemap.txt"
                }
            ],
            "stale": [
                {
                    "reason": "values",
                    "detail": "page_names"
                }
            ],
            "after": []
        }
    ]
}
```

`root` is the root's absolute path, and every other path is relative to it, `out`, the output directory, included. `records` holds one record per rule, each `each=` row its own, and one per task, in the order the `fac.py` files define them: every one for `--list`, those the targets resolve to for `--list TARGET...`, and for `--check`, every rule a build of the targets reaches. Each record holds:

| Key | Holds |
| --- | --- |
| `id` | The target that builds this record alone: a rule's first output, a task's name, or a virtual output such as `page[about]` |
| `name` | Its name, as `--list` prints it |
| `kind` | `rule` or `task` |
| `doc` | Its function's docstring, or `null` |
| `default` | Whether it is a default |
| `location` | Where its `fac.py` declares it, as `{"file", "line", "column"}` |
| `inputs` | Each input, shaped by its kind, below |
| `outputs` | Each output, shaped by its kind, below |
| `stale` | `--check` only: why a build would execute it, as `{"reason", "detail"}`, a word from the [`-v` table](#see-what-ran) and what changed. Empty where it is up to date |
| `after` | `--check` only: the `id` of each stale rule upstream that may make it execute once that one does |

| Input or output | Shape |
| --- | --- |
| A file input | `{"kind", "path"}`, the `kind` `input`, `order-only`, or `added`, for a file its recipe reported in its last execution |
| A virtual input | `{"kind": "input", "store", "key"}`, `store` the store's name as messages show it and `key` the key's `repr` |
| A [virtual source](./5-virtual-outputs.md#virtual-sources) | `{"kind": "input", "fingerprint", "key"}`, `fingerprint` the signature function's qualified name |
| A file output | `{"path"}` |
| A virtual output | `{"id", "store", "key"}` |

Ignore keys, and `kind` and `reason` values, that you do not know: a release may add them, and a script that ignores them keeps working.

## See where the time goes

*(0.4)* `fac --timings` prints, before the closing line, where the invocation's time went: each phase from the interpreter's start to saving the state, each `fac.py`'s execution with the slowest imports it starts, the slowest rules and tasks that executed, and the critical path, the chain of them that the build waited on longest. With `--json`, it prints the same as one line of JSON on stderr, since stdout belongs to the commands. Its phases are Facere's internals, so read it to find what slows a build, not to script against: it may change in any release.

[<- Virtual outputs](./5-virtual-outputs.md) | [Best practices ->](./7-best-practices.md)

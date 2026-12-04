# Best practices

Facere checks what it can see: undeclared paths *(0.4)*, two rules outputting one path, an output changed after its rule finished *(0.4)*, an output edited by hand. These practices cover what it cannot see. What your project builds is your decision, so each states what Facere will do, and you choose the rebuilds you want.

## Hidden inputs

These stay out of every fingerprint, so a change to one executes nothing until you declare it:

- **What a recipe reads while it executes** besides its inputs and values, such as an environment variable through `os.environ`, the time, the user, the host name, or the network.
- **Variables inherited from your shell**, which every command receives.
- **Files read without being declared**, such as a header a compile includes or a config file a tool finds on its own. Declare them as inputs, or report what a tool read through `fac.add_inputs` *(0.4)*. Facere fails a recipe that uses an undeclared file under the root *(0.4)*, by naming it in a command or opening it in Python, unless the recipe reported it first. That check cannot see a path glued to its flag, as in `-Ibuild/gen`, a file opened from a thread the recipe starts, or a file in a hidden directory that no rule outputs. *(planned)* It will see a path glued to `-I`, `-L`, `-T`, or `@`. It also cannot see that a command wrote a file under the root, so keep scratch files in the output directory.
- **Code outside your project.** The standard library, Facere, and installed packages are hashed by name only, so upgrading a package, Python to a patch release, or Facere executes nothing, unless the Facere release changes what a fingerprint holds. A new Python minor release, as from 3.13 to 3.14, executes every rule. What a fingerprint holds is not part of any compatibility promise: a release may change it at the cost of executing every rule once.
- **Code your recipe calls** *(0.4)*, such as a helper in `fac.py`, a class, a shared module, or a function a value holds, and a constant only that code reads. Most edits to it, such as a refactor or a fix that keeps the output, need no rebuild. Keep logic that shapes what a rule builds where a fingerprint sees it: in the recipe, in a value the recipe passes, as the getting-started `fill` takes the site's name from its callers, or in a file the rule declares as an input, such as a generator script it runs. After an edit that still changes what rules build, raise `fac.epoch(n)` in the root `fac.py`, which executes every rule once on every machine. A method bound to a library's hidden object, as `from random import choice` gives, counts by that object's state, which changes every invocation, so call `random.choice` through `import random` instead.
- **Values filled on first use**, such as a `functools.cached_property`, which change a value's fingerprint when code at load time fills them.
- **Programs.** No program a command launches joins the fingerprint, so upgrading a compiler executes nothing. Declare one as an input, as with `compiler: fac.Input = shutil.which("cc")`, or pin its version in a value. Either way, what it runs indirectly, such as `as` and `ld` behind `gcc`, and the shared libraries it loads, stay out.
- **Files a rule writes but does not declare**, which Facere neither tracks nor rebuilds when edited by hand.
- **What a store cannot see** *(0.4)*. Facere sees a store's virtual outputs only through its own `read` and `stamp`, so a `read` that skips part of its file, or a `stamp` or a [virtual source](./5-virtual-outputs.md#virtual-sources)'s signature that misses a change, leaves that part or that change untracked.

Three features bring narrower gaps of their own. A new file in a hidden directory, an output directory, or behind a linked directory, or one written while a rule's recipe executes, can shadow a header that `fac.add_inputs` *(0.4)* recorded without making its rule stale, as can a new file a tool looked for and did not find, such as through `__has_include`. A file a recipe reports for the first time is checked for changes during that recipe *(0.4)*, which misses one made to a file outside your project, in a hidden directory, or behind a linked directory. *(0.4)* Facere skips reading a file whose size, timestamps, and inode match its last read, except a file that changed less than 2 seconds before the invocation that last read it, and a file on a network file system, any FUSE one, FAT, or exFAT, which it reads on every invocation. A network file system Facere takes for a local one, such as an overlay over NFS, can therefore hide an edit.

Facere works the same whether or not a recipe reads one of these: a header stamped with `datetime.now()` in its recipe holds the time of the rule's last execution. To make a change execute the rule instead, read the value at module level, where it joins the fingerprint: `STAMP = datetime.now().isoformat()` then executes what reads it on every invocation, and `os.environ.get("FLAVOR")` whenever the variable changes. Pass a per-run value to a task after `--` *(0.2)*.

A variable set in Python, through `env=` for one command or `fac.env` *(0.2)* for all of them, joins the fingerprint. That suits `LC_ALL` for a tool whose output follows the locale, such as `sort`, and `CPATH` or `PKG_CONFIG_PATH` where a compile or a configure script reads them. Setting one to `None` keeps a value a developer's shell exports from reaching the command.

## Immutable outputs

An output changes only by its own rule replacing it whole. Facere leaves the previous output in place when a rule executes again, and compares every output against its record, so:

- Never modify, move, or delete another rule's output. Write a new file from it instead, as `strip -o` does, and copy files into a directory you assemble from other rules' outputs. Moving a file out of another rule's output deletes that output, so the invocation fails, or the next one rebuilds it.
- Appending to your own previous output piles up content once per execution.
- Delete your own previous output before a tool that updates it in place: `ar r`, `zip`, `tar -r`, `uv build --out-dir`, `pip install --target`, and `shutil.copytree(dirs_exist_ok=True)` all keep what the last execution left, so a deleted source's object still links and an old wheel still gets published. A tool that may write nothing, such as protoc for a spec that defines no service, leaves the last execution's file, which Facere then records as current. Clear a directory output with `shutil.rmtree`, or *(planned)* mark the rule `clear=True` so Facere deletes its outputs before the recipe executes.

```python
# Bad: a page removed from PAGES stays in the archive
@fac.rule
def archive(pages: list[fac.Input] = PAGES, path: fac.Output = ARCHIVE):
    fac.run("zip", path, pages)
```

```python
# Good
@fac.rule
def archive(pages: list[fac.Input] = PAGES, path: fac.Output = ARCHIVE):
    if os.path.exists(path):
        os.remove(path)
    fac.run("zip", path, pages)
```

```python
# Bad: the wheel and manual vanish from their rules' outputs
@fac.rule
def dist(wheel: fac.Input = WHEEL, manual: fac.Input = MANUAL, folder: fac.Output = DIST):
    if os.path.exists(folder):
        shutil.rmtree(folder)
    os.makedirs(folder)
    shutil.move(wheel, folder)
    shutil.move(manual, folder)
```

```python
# Good
@fac.rule
def dist(wheel: fac.Input = WHEEL, manual: fac.Input = MANUAL, folder: fac.Output = DIST):
    if os.path.exists(folder):
        shutil.rmtree(folder)
    os.makedirs(folder)
    shutil.copy2(wheel, folder)
    shutil.copy2(manual, folder)
```

## Tests and deploys

A task executes whenever asked, and a rule only when stale, so the choice decides when a test repeats. A test written as a rule keeps its cached pass until an input changes, however much else its verdict depends on, while a task gives a fresh verdict every time.

```python
# A pass stands until an input changes
@fac.rule
def tests(program: fac.Input = TEST_BINARY, log: fac.Output = TEST_LOG):
    fac.run(program, stdout=log)
```

```python
# Every request runs the tests
@fac.task
def tests(programs: list[fac.Input] = TEST_BINARIES):
    for program in programs:
        fac.run(program)
```

A rule that inputs a file a task writes treats it as a source, so the rule fails on a fresh clone and is never ordered after the task.

## Command arguments

Pass each argument separately, and do file work in Python. Facere runs commands without a shell, so `fac.run("mkdir -p build")` looks for a program named `mkdir -p build`. Reaching for a shell instead, through `os.system` or `shell=True`, ties the build to one platform's shell, and hides the paths from the undeclared-path check.

```python
# Bad: needs a POSIX shell, and Facere sees neither pandoc nor the paths
subprocess.run(f"mkdir -p {folder} && pandoc {source} -o {html}", shell=True, check=True)
```

```python
# Good
os.makedirs(folder, exist_ok=True)
fac.run("pandoc", source, "-o", html)
```

Give each path its own argument, or put it after `=`. `fac.run` *(0.4)* checks each argument and the parts of a flag split at `=` and `,`, so a path glued to its flag, as in `-Tsrc/link.ld`, escapes the check, and editing that undeclared file never executes the rule. *(planned)* A path glued to `-I`, `-L`, `-T`, or `@` will be checked too.

## Identical outputs

A rule downstream executes only when an output it inputs comes out different, so an output that differs on every execution carries each one downstream. To stop downstream rules executing where nothing changed, write identical bytes:

- **Listings.** Sort `os.listdir`, `os.scandir`, `os.walk`, and `glob.glob`, which return filesystem order. `fac.sources` *(0.2)* is already sorted.
- **Sets.** A set of strings iterates in a different order in every process, so a list, a command, or file content built by iterating one changes between runs. A list built from one at module level changes the rule's fingerprint, so it executes every time. Use `sorted()`, or a `dict` for insertion order.
- **Archives.** `shutil.make_archive` records file mtimes, the current user, and the time. `fac.write_archive` *(planned)* fixes them, as do `zipfile` and `tarfile` with sorted items, fixed times, owners, and modes, and gzip's `mtime=0`. From the command line, use GNU `tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner`, then `gzip -n`.

## Rule granularity

Write one rule per independent output and one per tool invocation. Facere re-executes a rule whole, so batching independent files re-executes them all when one changes. Splitting one invocation is worse: several rules each declaring one of its files all write every file, an undeclared race once they execute at once *(0.4)*. Batch only tools with a heavy startup, such as a JVM or Nuitka. Many small results that belong together, such as the rows of one table, stay one rule each as the virtual outputs of a [store](./5-virtual-outputs.md) *(0.4)*, never one file each only to be tracked.

## Names for many rules

A name on the command line selects every rule its function defines, so `fac page` builds each page. Name the function for what one rule makes, in the singular, since a failure names one rule: `rule 'page' (build/pages/about.html)`. `name=` replaces the name where the function's own would read badly on the command line, at the cost of the code and the command line calling the rules by different names.

## Orphaned outputs

Delete the old file yourself when you rename or remove an output, since Facere leaves it on disk, as it leaves a removed rule's virtual output in its store. An orphan does harm once something lists its directory: a linker search path finds an old `libfoo.a`, or `glob(f"{dist}/*")` uploads an old wheel. Input declared paths rather than listing a directory. A rule that still inputs the old path builds from the orphan, which Facere takes as a source, as it takes any file no rule outputs, and fails on a fresh clone.

## Advanced

### Stamp files

Record what a rule did, never an empty stamp. Facere compares content, and a stamp's content never changes, so nothing that inputs it ever re-executes on its account. Write something that changes exactly when the result does, such as the installed package list or a tool's `--version` output.

```python
# Bad: consumers never see an install change
@fac.rule
def install(lock: fac.Input = "package-lock.json", stamp: fac.Output = fac.out("npm.stamp")):
    fac.run("npm", "ci")
    open(stamp, "w").close()
```

```python
# Good
@fac.rule
def install(lock: fac.Input = "package-lock.json", record: fac.Output = fac.out("npm-ls.txt")):
    fac.run("npm", "ci")
    fac.run("npm", "ls", "--all", stdout=record)
```

### Module-level code

Module-level code runs on every invocation, `--list` and `--check` *(0.4)* included, so a probe there costs its spawn each time. A rule's output read there holds the previous run's content, so the build lags one run behind, and fails on a fresh clone. To make a program count without a spawn, [declare it as an input](#hidden-inputs). To check its version, probe in a rule marked `always=True` *(0.4)* whose output its consumers input, so they execute only when the version changes, and a missing or old gcc fails every invocation that needs it:

```python
@fac.rule(always=True)
def gcc_version(path: fac.Output = GCC_VERSION):
    version = fac.capture("gcc", "-dumpversion").strip()
    assert int(version.split(".")[0]) >= 14, f"gcc 14 or newer required, found {version}"
    fac.write_text(path, f"{version}\n")
```

### Scratch files

Name every scratch file after one of the rule's own outputs, since output paths are unique. Facere cannot see writes: two rules writing one undeclared path, such as a shared depfile name, race when they execute at once *(0.4)*, and the invocation still passes. Never read another rule's scratch file, since that orders nothing.

Once a tool succeeds, report what it read through `fac.add_inputs` *(0.4)*, or editing a file it read executes nothing. [Building a C program](./9-building-c.md) shows this for a compiler's depfile. Never report a file the recipe deletes, since a file gone when reported, or removed afterward, fails the rule. Report files only: *(0.4)* a directory fails the rule, so declare a directory a recipe reads as a `fac.Input`. Declare a file a tool writes outside the output directory as an output: when reported instead, it reads as changed during every execution, so its rule executes on every invocation, and `fac` warns from the second.

Keep a tool's deliberate incremental state, such as MSVC's `/INCREMENTAL` or `tsc`'s `.tsbuildinfo`, in a scratch file named after the rule's output, and turn it off for release outputs.

Point caches that tools drop beside the sources into the output directory, or turn them off, or `fac.sources` *(0.2)* globs pick them up as inputs: `PYTHONPYCACHEPREFIX` for `__pycache__`, and `--cache-dir` where a tool offers one. Hidden caches, such as `.pytest_cache`, need nothing, since globs skip hidden paths unless the glob names them.

### Generated file names

Declare every file a generator writes, deriving the names at collection, as from each spec's name, or passing the tool a flag that fixes them. A file a generator names for itself is an undeclared scratch file, which a rule can read without being ordered after the generator. Where the names cannot be known, declare the directory as one output and consume it in one rule.

```python
# Good: protoc's names follow from each spec's
PROTO_RULES = [
    {"spec": spec, "source": fac.out(spec, ".pb.cc"), "header": fac.out(spec, ".pb.h")}
    for spec in PROTOS
]


@fac.rule(each=PROTO_RULES)
def proto(spec: fac.Input, source: fac.Output, header: fac.Output):
    fac.run("protoc", f"--cpp_out={fac.out()}", spec)
```

### Network access

*(planned)* An ordinary rule with an unpinned download executes only when Facere would rebuild its output anyway, so the data stays as it was. Passing `sha256=` to `fac.fetch` pins it, and `always=True` fetches on every invocation, with its consumers executing again only when the bytes change. A store over HTTP *(0.4)* asks for its stamp once in every build that needs its virtual outputs, again after each task the build executes, and once more at the end of a build that wrote to it, so a stamp the server keeps cheap, such as a collection's ETag, costs least.

### Minimum version

Omit `fac.minimum_version` unless the `fac.py` may meet a Facere older than the latest release, as on machines that upgrade Facere on a schedule of their own. There, call it at the top of `fac.py` with the oldest release whose behavior the file relies on, as in `fac.minimum_version("0.2")`, so an older Facere fails at once, naming how to upgrade, rather than misread the file.

[<- Debugging and tracing](./6-debugging.md) | [Terminology ->](./8-terminology.md)

"""One C program built two ways, each configuration compiling every source with flags of its own. It needs `uv`, whose `uvx` runs the compiler."""

import os
import shutil
import sys

import facere as fac

ZIG_VERSION = "0.16.0"
CC = ["uvx", "--from", f"ziglang=={ZIG_VERSION}", "python-zig", "cc"]
WARNINGS = ["-Wall", "-Wextra"]
# Change release's BUILD_NAME and release's compiles and link execute, while debug's stay up to date.
CONFIGS = {
    "debug": ["-O0", "-g", '-DBUILD_NAME="debug"'],
    "release": ["-O2", "-s", '-DBUILD_NAME="release"'],
}
SOURCES = fac.sources("src/*.c")
PROGRAM_NAME = "app.exe" if sys.platform == "win32" else "app"

OBJECT_FILE_RULES = []
APP_RULES = []
RUN_TASKS = []
# Each configuration is a scope, so its rules and task answer to names such as `release.app`, and
# `scope.out` places their outputs in its own directory, such as `build/release/`.
for config in CONFIGS:
    scope = fac.scope(config)
    objects = []
    for source in SOURCES:
        obj = scope.out(source, ".o")
        OBJECT_FILE_RULES.append(
            {"scope": scope, "source": source, "obj": obj, "cflags": CONFIGS[config]}
        )
        objects.append(obj)
    program = scope.out(PROGRAM_NAME)
    APP_RULES.append({"scope": scope, "objects": objects, "program": program})
    RUN_TASKS.append({"scope": scope, "program": program})

# A link holds a whole program in memory, so one executes at a time, while the compiles use every CPU.
LINKS = fac.pool(1)


# A depfile is a Makefile fragment: the object, a colon, then each file the compile read. A space
# in a path is written `\ `, and a trailing `\` continues a line.
def parse_depfile(path):
    text = fac.read_text(path).replace("\\\n", " ").replace("\\ ", "\0")
    files = text.partition(": ")[2].split()
    return [file.replace("\0", " ") for file in files]


# Editing a header executes the compiles whose depfiles list it, in each configuration.
@fac.rule(each=OBJECT_FILE_RULES)
def object_file(scope: fac.Scope, source: fac.Input, obj: fac.Output, cflags):
    fac.run(CC, WARNINGS, cflags, "-MD", "-MF", f"{obj}.d", "-c", source, "-o", obj)
    fac.add_inputs(parse_depfile(f"{obj}.d"))


# `fac release.app`, or `fac build/release/app` by its path, builds one program and only what it
# needs. Being a default of its scope, it is also what `fac release` builds, and `fac '*.app'`
# builds every configuration's.
@fac.rule(each=APP_RULES, default=True, pool=LINKS)
def app(scope: fac.Scope, objects: list[fac.Input], program: fac.Output):
    fac.run(CC, objects, "-o", program)


# `fac release.run -- a b` builds the release if stale, then runs it with what follows `--`.
@fac.task(each=RUN_TASKS)
def run(scope: fac.Scope, args: fac.Args, program: fac.Input):
    fac.run(program, args)


# A group names targets as the command line writes them, so `fac run -- a b` runs every
# configuration's program in turn, each with what follows `--`.
fac.group("run", "*.run")


@fac.task
def clean():
    if os.path.exists(fac.out()):
        shutil.rmtree(fac.out())

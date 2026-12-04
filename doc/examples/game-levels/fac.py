"""A small game whose levels build in levels/, from maps drawn in text and a tileset copied in from another project. It needs nothing but Python."""

import os
import shutil
import sys

import facere as fac

# vendor/ holds copies of other projects. The fac.py in vendor/tiles names its files from its own
# directory, so loaded into this graph its paths would miss. Excluding vendor/ keeps that fac.py
# from loading, while `fac -C vendor/tiles` still builds the tileset as a project of its own.
fac.exclude("vendor")
GAME = "game.py"
# The rule `pack` in levels/fac.py outputs this path. Every fac.py that loads joins one graph, so
# `play` waits for that rule, and an edited map executes it first.
LEVELS = fac.out("levels/levels.json")


@fac.task
def play(game: fac.Input = GAME, levels: fac.Input = LEVELS):
    fac.run(sys.executable, game, levels)


# Deleting build/ forgets every record, so the next `fac` executes every rule.
@fac.task
def clean():
    if os.path.exists(fac.out()):
        shutil.rmtree(fac.out())

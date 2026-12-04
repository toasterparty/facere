"""The game's levels, each a map drawn in text in this directory, packed into one file the game loads."""

import json
from pathlib import PurePosixPath

import facere as fac

# Paths in every fac.py start from the root, so fac.here names the files beside this one, here
# levels/*.txt. A new map joins the build by existing.
MAPS = fac.sources(fac.here("*.txt"))
# A file in the excluded vendor/, still an input, since fac.exclude keeps only fac.py files from
# loading. Editing the tileset executes `pack`.
TILES = "vendor/tiles/tiles.txt"
LEVELS = fac.out(fac.here("levels.json"))


# Its name is dotted by its directory, so `fac levels.pack` builds it alone.
@fac.rule(default=True)
def pack(maps: list[fac.Input] = MAPS, tiles: fac.Input = TILES, output: fac.Output = LEVELS):
    names = {}
    for line in fac.read_text(tiles).splitlines():
        names[line[0]] = line[2:]
    levels = {}
    for drawing in maps:
        rows = []
        for line in fac.read_text(drawing).splitlines():
            rows.append([names[char] for char in line])
        levels[PurePosixPath(drawing).stem] = rows
    fac.write_text(output, json.dumps(levels) + "\n")

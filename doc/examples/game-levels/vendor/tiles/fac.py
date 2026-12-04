"""A tileset, copied in from a project of its own: each line of tiles.txt gives a tile's character and name, and its build writes the table its docs show. Build it with `fac -C vendor/tiles`."""

import facere as fac

TILES = "tiles.txt"
TABLE = fac.out("tiles.md")


@fac.rule(default=True)
def table(tiles: fac.Input = TILES, output: fac.Output = TABLE):
    text = "| Character | Tile |\n| --- | --- |\n"
    for line in fac.read_text(tiles).splitlines():
        text += f"| `{line[0]}` | {line[2:]} |\n"
    fac.write_text(output, text)

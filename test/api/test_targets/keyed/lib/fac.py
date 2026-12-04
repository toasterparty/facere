import json
import os

import facere as fac


class Notes:
    """Values kept as one JSON object in a file."""

    def __init__(self, path):
        self.path = path

    def stamp(self):
        return None

    def read(self, keys):
        return json.loads(fac.read_text(self.path)) if os.path.exists(self.path) else {}

    def update(self, changed):
        fac.write_text(self.path, json.dumps({**self.read(changed), **changed}, sort_keys=True))


NOTES = Notes("notes.json")


@fac.rule(
    each=[{"note": fac.Virtual(slug, store=NOTES), "slug": slug} for slug in ("about", "home")]
)
def note(note: fac.Output[fac.Virtual], slug: str):
    fac.write(note, slug)

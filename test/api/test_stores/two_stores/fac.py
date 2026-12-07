import facere as fac


class Lines(fac.FileStore):
    def read(self):
        rows = {}
        for line in fac.read_text(self.path).splitlines():
            key, _, text = line.partition("=")
            rows[key] = text
        return rows

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


class Shouting(fac.FileStore):
    def read(self):
        rows = {}
        for line in fac.read_text(self.path).splitlines():
            key, _, text = line.partition("=")
            rows[key] = text.lower()
        return rows

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text.upper()}\n" for key, text in rows.items()))


LINES = Lines(fac.out("lines.txt"))
SHOUTING = Shouting(fac.out("shouting.txt"))
ROW_RULES = [
    {"output": fac.Virtual("a", store=LINES), "text": "alpha"},
    {"output": fac.Virtual("b", store=SHOUTING), "text": "beta"},
    {"output": fac.Virtual("c", store=SHOUTING), "text": "gamma"},
]


@fac.rule(each=ROW_RULES, default=True)
def row(output: fac.Output[fac.Virtual], text):
    fac.write(output, text)

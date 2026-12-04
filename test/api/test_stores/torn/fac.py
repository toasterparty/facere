import facere as fac


class Table(fac.FileStore):
    """One `key=text` line per row, which a text holding `=` makes unreadable once written."""

    def read(self):
        rows = {}
        for line in fac.read_text(self.path).splitlines():
            key, text = line.split("=")
            rows[key] = text
        return rows

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


TABLE = Table(fac.out("table.txt"))


@fac.rule(default=True)
def equation(output: fac.Output[fac.Virtual] = fac.Virtual("sum", store=TABLE)):
    fac.write(output, "1+1=2")


@fac.rule
def shout(table: fac.Input = fac.out("table.txt"), output: fac.Output = fac.out("shout.txt")):
    fac.write_text(output, fac.read_text(table).upper())

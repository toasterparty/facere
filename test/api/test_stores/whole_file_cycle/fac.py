import facere as fac


class Table(fac.FileStore):
    def read(self):
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


TABLE = Table(fac.out("table.txt"))


@fac.rule
def row(
    output: fac.Output[fac.Virtual] = fac.Virtual("a", store=TABLE),
    shout: fac.Input = fac.out("shout.txt"),
):
    fac.write(output, fac.read_text(shout))


@fac.rule
def shout(table: fac.Input = fac.out("table.txt"), output: fac.Output = fac.out("shout.txt")):
    fac.write_text(output, fac.read_text(table).upper())

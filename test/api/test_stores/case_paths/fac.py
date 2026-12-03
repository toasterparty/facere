import facere as fac


class Table(fac.FileStore):
    def read(self):
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


UPPER = Table("build/Table.txt")
LOWER = Table("build/table.txt")


@fac.rule(output=fac.Virtual("a", store=UPPER))
def upper(output: fac.Output[fac.Virtual]):
    fac.write(output, "upper")


@fac.rule(output=fac.Virtual("b", store=LOWER))
def lower(output: fac.Output[fac.Virtual]):
    fac.write(output, "lower")

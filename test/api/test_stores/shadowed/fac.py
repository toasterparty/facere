import os

import facere as fac


class Table(fac.FileStore):
    def read(self):
        return dict(line.split("=") for line in fac.read_text(self.path).splitlines())

    def write(self, rows):
        fac.write_text(self.path, "".join(f"{key}={text}\n" for key, text in rows.items()))


CONFIG = fac.Virtual("config", store=Table(fac.out("table.txt")))
SEARCH = [fac.out("gen"), "include"]


def find(name, search):
    # Stands in for a compiler finding a header on its include path.
    found = next(f"{folder}/{name}" for folder in search if os.path.exists(f"{folder}/{name}"))
    fac.add_inputs([found])
    return fac.read_text(found).strip()


@fac.rule(default=True)
def configure(output: fac.Output[fac.Virtual] = CONFIG, search: list[str] = SEARCH):
    fac.write(output, find("config.h", search))


@fac.rule(default=True)
def generate(config: fac.Input[fac.Virtual] = CONFIG, folder: fac.Output = fac.out("gen")):
    os.makedirs(folder, exist_ok=True)
    fac.write_text(f"{folder}/config.h", "generated")


@fac.rule(default=True)
def other(output: fac.Output = fac.out("other.txt"), search: list[str] = SEARCH):
    fac.write_text(output, find("other.h", search))

"""Pages rendered from local Markdown, each published to a CMS's HTTP REST API, with a local list of titles built from what was published, all in one graph. It needs nothing but Python: `tools/fake_cms.py` stands in for the CMS, so start `python tools/fake_cms.py` in another terminal before running `fac`."""

import html
import json
import os
import re
import shutil
import urllib.request
from pathlib import PurePosixPath

import facere as fac

CMS_URL = "http://127.0.0.1:8000/pages"
TITLE = re.compile(r"<h1>(.*)</h1>")


class Pages:
    """A CMS's pages, keyed by slug, each one HTML document."""

    def __init__(self, url):
        self.url = url

    # One HEAD request for the collection's ETag. Where it matches the one recorded with the pages'
    # digests, Facere reads no page, so a second `fac` executes nothing. Stop the CMS and `fac`
    # fails here, since Facere cannot tell whether a page is stale. A CMS with no collection ETag
    # would return None, and every `fac` would read every page.
    def stamp(self):
        with urllib.request.urlopen(urllib.request.Request(self.url, method="HEAD")) as response:
            return response.headers["ETag"]

    def read(self, keys):
        with urllib.request.urlopen(self.url) as response:
            return json.load(response)

    # Receives every changed page at once, so a CMS with a bulk endpoint would take one request for
    # any number of pages, where this one takes a PUT per page.
    def update(self, changed):
        for slug, page in changed.items():
            request = urllib.request.Request(f"{self.url}/{slug}", page.encode(), method="PUT")
            urllib.request.urlopen(request).close()


# Annotated so a type checker checks Pages against the methods a store provides.
CMS: fac.Store[str, str] = Pages(CMS_URL)
# Add a page and its preview, its page, and `titles` execute. Delete one and only `titles`
# executes, while the CMS keeps the page, since Facere deletes nothing it no longer tracks.
SOURCES = fac.sources("pages/*.md")
PREVIEW_RULES = [{"source": source, "rendered": fac.out(source, ".html")} for source in SOURCES]
# One virtual output per page, keyed by its slug, the name of its Markdown file.
PAGES = []
PAGE_RULES = []
for rule in PREVIEW_RULES:
    output = fac.Virtual(PurePosixPath(rule["source"]).stem, store=CMS)
    PAGES.append(output)
    PAGE_RULES.append({"rendered": rule["rendered"], "output": output})
TITLES = fac.out("titles.txt")


def render(markdown):
    blocks = markdown.split("\n\n")
    rendered = [f"<h1>{html.escape(blocks[0].removeprefix('# '))}</h1>"]
    for text in blocks[1:]:
        if text.strip():
            rendered.append(f"<p>{html.escape(' '.join(text.split()))}</p>")
    return "\n".join(rendered) + "\n"


# No preview needs the CMS, so `fac preview` sends it no request, even while it is down.
@fac.rule(each=PREVIEW_RULES)
def preview(source: fac.Input, rendered: fac.Output):
    fac.write_text(rendered, render(fac.read_text(source)))


# Change a page on the CMS, as with
# `curl -X PUT --data-binary '<h1>x</h1>' http://127.0.0.1:8000/pages/about`, and that page's rule
# executes alone, since its virtual output no longer matches its record, restoring the value
# `titles` recorded.
@fac.rule(each=PAGE_RULES, default=True)
def page(rendered: fac.Input, output: fac.Output[fac.Virtual]):
    fac.write(output, fac.read_text(rendered))


# Inputs every page, so editing the text of one page executes its preview, its page, and this.
@fac.rule(default=True)
def titles(pages: list[fac.Input[fac.Virtual]] = PAGES, listing: fac.Output = TITLES):
    lines = []
    for page in pages:
        title = TITLE.search(fac.read(page))
        assert title, f"page {page.key} has no <h1>"
        lines.append(f"{page.key}: {title.group(1)}\n")
    fac.write_text(listing, "".join(lines))


# Deleting `build/` forgets every record, so the next `fac` executes every rule, while the CMS
# keeps its pages.
@fac.task
def clean():
    if os.path.exists(fac.out()):
        shutil.rmtree(fac.out())

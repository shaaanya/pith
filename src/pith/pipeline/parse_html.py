"""Pure web page parsing: bytes in, text and metadata out. No network, no home, no config, no env."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pith.pipeline import pagedates, structured
from pith.pipeline.htmltext import extract_main
from pith.pipeline.parse_limits import ParseLimits

_WALL = re.compile(
    r"log ?in to (continue|read|view)|sign ?in to (continue|read|view)|"
    r"subscribe to (continue|read)|subscribers only|"
    r"create (a free )?account to (continue|read)|enable javascript|"
    r"verify you are (a )?human",
    re.I,
)


@dataclass
class ParsedPage:
    """What a page says: title, author, main text (with its citable sections when the page carries its own
    data), metadata, and whether it is a login wall or paywall with nothing to read."""

    title: str
    author: str | None
    text: str
    sections: list[tuple[str, str]] | None = None
    metadata: dict = field(default_factory=dict)
    walled: bool = False
    truncated: bool = False


def decode(data: bytes, charset: str | None = None) -> str:
    """Bytes to text with the declared charset, UTF-8 when it is absent or unknown."""
    try:
        return data.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _heading(text: str) -> str:
    """The page's first line without its markdown marker (its main heading)."""
    return (text.lstrip().splitlines() or [""])[0].lstrip("# ").strip()


def parse_html(data: bytes, url_hint: str, limits: ParseLimits, charset: str | None = None) -> ParsedPage:
    """Main content of an HTML page. url_hint resolves relative links and titles a page without one."""
    html = decode(data, charset)
    title, text, links, meta = extract_main(html, url_hint)
    ld = structured.json_ld(html)
    rec = structured.best_record(ld + structured.microdata(html))
    meta = dict(meta)
    declared = pagedates.from_page(meta.pop("date_meta", {}), ld)
    if declared:
        meta["dates"] = declared
    if rec and rec.kind != "article" and rec.name.lower() not in f"{title} {_heading(text)}".lower():
        rec = None  # site-wide markup (every page says "LocalBusiness"): only the page's own subject counts
    walled = len(text) < 200 or (len(text) < 1500 and _WALL.search(text))
    if walled and rec and rec.kind == "article" and len(rec.body) >= 200:
        text, walled = rec.body, False  # a paywalled page often still ships its article body as data
    if walled and not (rec and rec.kind != "article" and (rec.fields or rec.ingredients)):
        return ParsedPage(title or url_hint, meta.get("author"), text, walled=True)
    extra, sections = {}, None
    if rec and rec.kind != "article":
        # the page's own data, stored as its own citable segment; units are verified against it later
        block = structured.render(rec)
        sections = [("structured", block), ("body", text)] if text else [("structured", block)]
        text = f"{block}\n\n{text}" if text else block
        extra = {"shape": rec.shape, "structured": {
            "units": structured.units(rec), "label": rec.label,
            "complete": rec.complete() and (rec.kind == "recipe" or len(text) < 1500)}}
    cut = len(text) > limits.max_text_chars
    if cut:
        text = text[:limits.max_text_chars]
        sections = None
    return ParsedPage(title or (rec.name if rec else "") or url_hint, meta.get("author"), text, sections,
                      {**meta, "links": links[:limits.max_links], **extra}, truncated=cut)

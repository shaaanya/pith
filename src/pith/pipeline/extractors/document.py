"""docx / pptx / xlsx / epub via stdlib zipfile + ElementTree."""
from __future__ import annotations

import re
import zipfile
from xml.etree import ElementTree as ET

from pith.pipeline.extractors.base import (
    Extracted, ExtractCtx, NeedsClarificationError, register)
from pith.pipeline.htmltext import extract_main

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


class _Budget:  # pylint: disable=too-few-public-methods  # tiny stateful guard
    """Caps total decompressed bytes across members (zip-bomb guard)."""

    def __init__(self, zf: zipfile.ZipFile, limit: int):
        self.zf, self.left, self.limit = zf, limit, limit

    def read(self, name: str) -> bytes:
        """Bytes of member `name`, charging its size against the budget."""
        with self.zf.open(name) as f:
            data = f.read(self.left + 1)
        self.left -= len(data)
        if self.left < 0:
            raise NeedsClarificationError(f"document expands beyond max_fetch_bytes ({self.limit})")
        return data

    def xml(self, name: str) -> ET.Element:
        """Parse member `name`, charging its size against the budget."""
        return ET.fromstring(self.read(name))


def _num(name: str) -> int:
    return int(re.search(r"(\d+)\.xml$", name).group(1))


def _table_text(tbl: ET.Element, ns: str) -> str:
    """A table as tab-separated rows (cells with several paragraphs joined by a space); rows with no text
    are dropped."""
    rows = []
    for tr in tbl.iter(ns + "tr"):
        cells = [" ".join(t for t in ("".join(x.text or "" for x in p.iter(ns + "t")).strip()
                                      for p in tc.iter(ns + "p")) if t)
                 for tc in tr.findall(ns + "tc")]
        if any(cells):
            rows.append("\t".join(cells))
    return "\n".join(rows)


def _tables(root: ET.Element, ns: str, prefix: str = "") -> list[tuple[str, str]]:
    found = [_table_text(t, ns) for t in root.iter(ns + "tbl")]
    return [(f"{prefix}table={k}", t) for k, t in enumerate((t for t in found if t), 1)]


def _docx(b: _Budget) -> list[tuple[str, str]]:
    lines = []
    root = b.xml("word/document.xml")
    for p in root.iter(W + "p"):
        text = "".join(t.text or "" for t in p.iter(W + "t")).strip()
        if not text:
            continue
        st = p.find(f"{W}pPr/{W}pStyle")
        m = (re.fullmatch(r"(?:Heading|heading)(\d)", st.get(W + "val", ""))
             if st is not None else None)
        lines.append(f"{'#' * int(m.group(1))} {text}" if m else text)
    return [("document", "\n\n".join(lines))] + _tables(root, W)


RELNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _targets(b: _Budget, part: str, folder: str) -> dict[str, str]:
    """{relationship id: member path} from `<folder>/_rels/<part>.rels`."""
    rels = f"{folder}/_rels/{part}.rels"
    if rels not in b.zf.namelist():
        return {}
    return {r.get("Id"): f"{folder}/{r.get('Target').lstrip('/').removeprefix(folder + '/')}"
            for r in b.xml(rels) if r.get("Id") and r.get("Target")}


def _col(ref: str) -> int:
    """Zero-based column of a cell reference ("B7" -> 1, "AA3" -> 26)."""
    n = 0
    for ch in re.match(r"[A-Za-z]*", ref or "").group().upper():
        n = n * 26 + ord(ch) - 64
    return max(n - 1, 0)


def _pptx(b: _Budget) -> list[tuple[str, str]]:
    names = sorted((n for n in b.zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                   key=_num)
    try:  # presentation order (the deck's slide list), not file-name order
        rid = _targets(b, "presentation.xml", "ppt")
        ordered = [rid[i.get(RELNS + "id")] for i in b.xml("ppt/presentation.xml").iter(
            "{http://schemas.openxmlformats.org/presentationml/2006/main}sldId")]
        if ordered and set(ordered) <= set(names):
            names = ordered + [n for n in names if n not in ordered]
    except (KeyError, ET.ParseError):
        pass
    out = []
    for n in names:
        root = b.xml(n)
        paras = ["".join(t.text or "" for t in p.iter(A + "t")).strip() for p in root.iter(A + "p")]
        out.append((f"slide={_num(n)}", "\n\n".join(p for p in paras if p)))
        out += _tables(root, A, f"slide={_num(n)};")
    return out


def _xlsx(b: _Budget) -> list[tuple[str, str]]:
    """One section per sheet: "Sheet: <name>" then tab-separated rows. Cells are placed by their column
    reference (Excel omits empty cells, so reading in XML order would shift values under the wrong header)."""
    shared = []
    if "xl/sharedStrings.xml" in b.zf.namelist():
        shared = ["".join(t.text or "" for t in si.iter(S + "t"))
                  for si in b.xml("xl/sharedStrings.xml").iter(S + "si")]
    names = sorted((n for n in b.zf.namelist()
                    if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=_num)
    titles = {}
    try:
        rid = _targets(b, "workbook.xml", "xl")
        for sh in b.xml("xl/workbook.xml").iter(S + "sheet"):
            if sh.get(RELNS + "id") in rid:
                titles[rid[sh.get(RELNS + "id")]] = sh.get("name") or ""
    except (KeyError, ET.ParseError):
        pass
    out = []
    for n in names:
        rows = []
        for row in b.xml(n).iter(S + "row"):
            cells: dict[int, str] = {}
            for pos, c in enumerate(row.iter(S + "c")):
                v = c.find(S + "v")
                if c.get("t") == "s" and v is not None:
                    # empty/negative/non-numeric index: empty cell, never shared[-1]
                    idx = int(v.text) if v.text and v.text.strip().isdecimal() else len(shared)
                    val = shared[idx] if idx < len(shared) else ""
                elif c.get("t") == "inlineStr":
                    val = "".join(t.text or "" for t in c.iter(S + "t"))
                else:
                    val = v.text if v is not None and v.text else ""
                cells[_col(c.get("r")) if c.get("r") else pos] = val
            if any(cells.values()):
                rows.append("\t".join(cells.get(i, "") for i in range(min(max(cells), 255) + 1)))
        title = titles.get(n)
        out.append((f"sheet={_num(n)}", ("Sheet: " + title + "\n" if title else "") + "\n".join(rows)))
    return out


def _epub(b: _Budget) -> list[tuple[str, str]]:
    """Chapters in reading order (the OPF spine), one section each: locator chapter=N."""
    opf = b.xml("META-INF/container.xml").find(".//{*}rootfile").get("full-path")
    root = b.xml(opf)
    base = opf.rpartition("/")[0]
    hrefs = {i.get("id"): i.get("href") for i in root.iterfind(".//{*}item")}
    out = []
    for ref in root.iterfind(".//{*}itemref"):
        href = hrefs.get(ref.get("idref"))
        if not href or not href.lower().endswith((".xhtml", ".html", ".htm")):
            continue
        name = f"{base}/{href}" if base else href
        try:
            html = b.read(name.replace("%20", " ")).decode("utf-8", "replace")
        except KeyError:
            continue
        text = extract_main(html, "")[1].strip()
        if text:
            out.append((f"chapter={len(out) + 1}", text))
    return out


@register("document")
def extract(ctx: ExtractCtx) -> Extracted:
    """Extract docx/pptx/xlsx text as located sections (size- and expansion-capped)."""
    sha = ctx.row["blob_sha256"]
    if not sha:
        raise NeedsClarificationError("document item has no file")
    path = ctx.blobs.path(sha)
    if path.stat().st_size > ctx.cfg.max_fetch_bytes:
        raise NeedsClarificationError(
            f"file larger than max_fetch_bytes ({ctx.cfg.max_fetch_bytes})")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise RuntimeError(f"not a valid office document: {e}") from e
    with zf:
        names = set(zf.namelist())
        b = _Budget(zf, ctx.cfg.max_fetch_bytes)
        if "word/document.xml" in names:
            sections = _docx(b)
        elif "ppt/presentation.xml" in names:
            sections = _pptx(b)
        elif "xl/workbook.xml" in names:
            sections = _xlsx(b)
        elif "META-INF/container.xml" in names:
            sections = _epub(b)
        else:
            raise NeedsClarificationError(
                "unsupported document format (supported: docx, pptx, xlsx, epub)")
    sections = [(loc, t) for loc, t in sections if t.strip()]
    if not sections:
        raise NeedsClarificationError("empty document: nothing to extract", pasteable=True)
    return Extracted(ctx.row["original_filename"] or "Untitled document", None,
                     ctx.row["canonical_url"], "document", "\n\n".join(t for _, t in sections),
                     sections=sections, original_sha=sha)

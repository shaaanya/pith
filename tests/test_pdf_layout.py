"""Deterministic layout: tables from PDF, docx and pptx; plain page text stays as it was."""
import io
import shutil
import zipfile

import pytest

from pith.pipeline import parse_pdf, parsers, runner
from pith.pipeline.extractors import pdf
from pith.pipeline.extractors.base import ExtractCtx
from pith.pipeline.extractors.document import extract as extract_document
from pith.pipeline.parse_limits import ParseLimits
from pith.pipeline.pdf_tables import find_tables
from pith.worker import Processed
from stubs.pdf_builder import build_pdf, lines, table

pytestmark = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler is not installed")

ROWS = [["Region", "Q1", "Q2", "Q3"], ["North", "1,200", "1,450", "1,610"],
        ["South", "980", "1,020", "1,130"], ["East", "2,300", "2,410", "2,555"]]
LEFT = ["Left column first line of prose", "continues here with more words", "and ends the left column."]
RIGHT = ["Right column starts here and", "it reads after the left one", "and finishes the page."]
ONE = ["Retrieval augmented generation combines search", "with a language model so answers cite",
       "the documents they came from."]


def extract(svc, name, data, kind=pdf.extract):
    iid = svc.inbox.submit(adapter="t", file=data, filename=name).id
    return kind(ExtractCtx(svc.inbox.get(iid), svc.blobs, svc.registry, svc.cfg)), iid


def test_table_becomes_its_own_section_with_alignment(svc):
    ex, _ = extract(svc, "t.pdf", build_pdf([lines(72, 720, ["Sales by region"]) + table(72, 690, ROWS)]))
    assert [loc for loc, _ in ex.sections] == ["page=1", "page=1;table=1"]
    rows = [ln.split() for ln in ex.sections[1][1].split("\n")]
    assert rows == ROWS


def test_two_column_text_keeps_reading_order_and_is_not_a_table(svc):
    ex, _ = extract(svc, "c.pdf", build_pdf([lines(72, 700, LEFT) + lines(320, 700, RIGHT)]))
    assert [loc for loc, _ in ex.sections] == ["page=1"]
    text = ex.sections[0][1]
    assert text.index("ends the left column") < text.index("Right column starts here")


def test_simple_page_is_unchanged(svc):
    ex, _ = extract(svc, "s.pdf", build_pdf([lines(72, 700, ONE)]))
    assert ex.sections == [("page=1", "\n".join(ONE))]
    assert "low_text_pages" not in ex.metadata


def test_layout_failure_falls_back_to_plain_text(svc, monkeypatch):
    real = parse_pdf._run_pdftotext

    def fail_layout(exe, data, limits, layout=False):
        if layout:
            raise RuntimeError("pdftotext failed")
        return real(exe, data, limits)
    monkeypatch.setattr(parse_pdf, "_run_pdftotext", fail_layout)
    ex, _ = extract(svc, "t.pdf", build_pdf([table(72, 690, ROWS)]))
    assert [loc for loc, _ in ex.sections] == ["page=1"]


def test_image_only_page_is_flagged_not_dropped(svc):
    ex, _ = extract(svc, "m.pdf", build_pdf([lines(72, 700, ONE), [], lines(72, 700, ONE)]))
    assert ex.metadata["low_text_pages"] == [2]
    assert [loc for loc, _ in ex.sections] == ["page=1", "page=3"]
    assert ex.metadata["pages"] == 3


def test_reader_without_tables_gives_the_old_sections(svc):
    class Plain:  # what a reader that only returns page texts gives back
        def pdf_pages(self, data, limits):
            return parse_pdf.PdfText(["Region  Q1  Q2  Q3\nNorth  1  2  3\nSouth  4  5  6"])
    parsers.install(Plain())
    try:
        ex, _ = extract(svc, "t.pdf", build_pdf([table(72, 690, ROWS)]))
    finally:
        parsers.install(None)
    assert [loc for loc, _ in ex.sections] == ["page=1"]


def test_find_tables_ignores_prose_and_two_rows():
    left, mid, right = "a long left sentence that keeps going", "a long middle sentence that goes on", "right words"
    prose = "\n".join(f"{left:<42}  {mid:<40}  {right}" for _ in range(3))
    assert find_tables(prose) == []
    assert find_tables("A   B   C\n1   2   3") == []


def test_table_page_is_a_verifiable_segment(svc, use_embedder):
    use_embedder(svc)
    iid = svc.inbox.submit(adapter="t", file=build_pdf([table(72, 690, ROWS)]), filename="t.pdf").id
    assert isinstance(runner.process(svc, iid), Processed)
    got = {r["locator"]: r["text"] for r in svc.conn.execute("SELECT locator, text FROM segments")}
    assert "page=1;table=1" in got and "2,555" in got["page=1;table=1"]


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def test_docx_table_cells(svc):
    def cell(t):
        return f"<w:tc><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:tc>"

    def row(*c):
        return "<w:tr>" + "".join(map(cell, c)) + "</w:tr>"
    body = ("<w:p><w:r><w:t>Intro</w:t></w:r></w:p><w:tbl>" + row("Item", "Cost") + row("Pens", "12")
            + row("", "") + "</w:tbl>")
    ex, _ = extract(svc, "d.docx", _zip({"word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"}),
                    extract_document)
    assert [loc for loc, _ in ex.sections] == ["document", "table=1"]
    assert ex.sections[1][1] == "Item\tCost\nPens\t12"
    assert "Pens" in ex.sections[0][1]


def test_pptx_table_cells(svc):
    def cell(t):
        return f"<a:tc><a:txBody><a:p><a:r><a:t>{t}</a:t></a:r></a:p></a:txBody></a:tc>"

    tbl = ("<a:tbl><a:tr>" + cell("Phase") + cell("Date") + "</a:tr><a:tr>" + cell("Beta") + cell("May")
           + "</a:tr></a:tbl>")
    ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    slide = f"<p:sld {A} xmlns:p='{ns}'><a:p><a:r><a:t>Plan</a:t></a:r></a:p>{tbl}</p:sld>"
    ex, _ = extract(svc, "d.pptx", _zip({"ppt/presentation.xml": "<x/>", "ppt/slides/slide1.xml": slide}),
                    extract_document)
    assert [loc for loc, _ in ex.sections] == ["slide=1", "slide=1;table=1"]
    assert ex.sections[1][1] == "Phase\tDate\nBeta\tMay"


def test_layout_tables_respect_the_byte_cap(monkeypatch):
    monkeypatch.setattr(parse_pdf, "MAX_TABLE_BYTES", 10)
    got = parse_pdf.layout_tables(build_pdf([table(72, 690, ROWS)]), ParseLimits())
    assert got == []

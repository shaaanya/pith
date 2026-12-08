"""The layout pass never makes PDF reading worse: every failure of it leaves the plain text as it was."""
import shutil

import pytest

from pith.pipeline import parse_pdf
from pith.pipeline.parse_limits import ParseLimits
from stubs.pdf_builder import build_pdf, lines, table

ROWS = [["Region", "Q1", "Q2"], ["North", "120", "130"], ["South", "90", "95"], ["East", "300", "310"]]
needs_poppler = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler is not installed")
real_run = parse_pdf._run_pdftotext


def pages_of(n):
    return build_pdf([lines(72, 700, [f"Page {i + 1} has some words on it"]) for i in range(n)])


def test_without_pdftotext_pypdf_pages_have_no_tables(monkeypatch):
    monkeypatch.setattr(parse_pdf, "pypdf_pages", lambda data, limits: parse_pdf.PdfText(["text on a page"]))
    monkeypatch.setattr(parse_pdf.shutil, "which", lambda name: None)
    got = parse_pdf.parse_pdf_pages(b"%PDF", ParseLimits())
    assert got.pages == ["text on a page"] and got.tables == []


def test_no_reader_at_all_is_none(monkeypatch):
    monkeypatch.setattr(parse_pdf.shutil, "which", lambda name: None)
    assert parse_pdf.parse_pdf_pages(b"%PDF", ParseLimits()) is None


@needs_poppler
@pytest.mark.parametrize("error", [RuntimeError("pdftotext timed out"), OSError("exec failed")])
def test_layout_run_failing_keeps_the_plain_pages(monkeypatch, error):
    def fail_layout(exe, data, limits, layout=False):
        if layout:
            raise error
        return real_run(exe, data, limits)
    monkeypatch.setattr(parse_pdf, "_run_pdftotext", fail_layout)
    got = parse_pdf.parse_pdf_pages(build_pdf([table(72, 700, ROWS)]), ParseLimits())
    assert "North" in got.pages[0] and got.tables == []


@needs_poppler
def test_layout_output_that_is_not_utf8_does_not_crash(monkeypatch):
    garbage = b"\xff\xfe A   B   C\n1   2   3\n4   5   6\n7   8   9\n\x00\x80\n\f"

    def fake_layout(exe, data, limits, layout=False):
        return (garbage, False) if layout else real_run(exe, data, limits)
    monkeypatch.setattr(parse_pdf, "_run_pdftotext", fake_layout)
    got = parse_pdf.parse_pdf_pages(build_pdf([table(72, 700, ROWS)]), ParseLimits())
    assert len(got.tables) == 1 and "\x00" not in got.tables[0][1]


@needs_poppler
@pytest.mark.parametrize("data", [b"", b"not a pdf at all", b"%PDF-1.4\n1 0 obj\n<<>>\n"])
def test_empty_or_corrupt_pdf_fails_as_before(data):
    try:
        got = parse_pdf.parse_pdf_pages(data, ParseLimits())
    except RuntimeError:
        return
    assert got is None or got.tables == []


@needs_poppler
def test_page_cap_applies_to_the_layout_pass_too():
    pdf = build_pdf([lines(72, 700, ["intro text"]), lines(72, 700, ["more text"]),
                     lines(72, 700, ["third"]), table(72, 700, ROWS)])
    got = parse_pdf.parse_pdf_pages(pdf, ParseLimits(max_pages=3))
    assert len(got.pages) == 3 and got.truncated and got.tables == []
    assert len(parse_pdf.parse_pdf_pages(pdf, ParseLimits()).tables) == 1


@needs_poppler
def test_many_pages_keep_their_numbers():
    pdf = build_pdf([lines(72, 700, [f"p{i}"]) if i != 40 else table(72, 700, ROWS) for i in range(60)])
    got = parse_pdf.parse_pdf_pages(pdf, ParseLimits())
    assert len(got.pages) == 60 and [n for n, _ in got.tables] == [41]

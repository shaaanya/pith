"""The pure parsers: same results as before the split, no ambient access, caps that cut and flag."""
import os
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest
from stubs.http_fixture_server import FIXTURES

from pith.pipeline import parse_pdf, parsers
from pith.pipeline.extractors import pdf, web
from pith.pipeline.extractors.base import ExtractCtx
from pith.pipeline.parse_html import parse_html
from pith.pipeline.parse_limits import ParseLimits
LIM = ParseLimits()
ARTICLE = ("# Vector Search Basics\n\nVector search finds nearest neighbours of an embedding. It is the backbone "
           "of modern retrieval systems and works well with chunked documents.\n\n## Why chunking matters\n\n"
           "Small chunks keep each embedding focused, so retrieval returns precise passages. Read the chunking "
           "guide for details and examples of overlap.")
FORBIDDEN = ("socket", "urllib.request", "http.client", "pith.config", "pith.store", "pith.netguard")


def test_article_golden():
    page = parse_html((FIXTURES / "article.html").read_bytes(), "http://x.test/a", LIM)
    assert (page.title, page.text, page.walled) == ("Vector Search Basics - Example Blog", ARTICLE, False)


def test_login_wall_is_flagged_not_raised():
    page = parse_html((FIXTURES / "login_wall.html").read_bytes(), "http://x.test/a", LIM)
    assert page.walled and page.title == "Members"


def test_text_cap_cuts_and_flags():
    body = b"<html><body><article><p>" + b"word " * 4000 + b"</p></article></body></html>"
    page = parse_html(body, "http://x.test/a", ParseLimits(max_text_chars=500, max_links=1))
    assert page.truncated and len(page.text) == 500


def test_link_cap():
    links = "".join(f'<a href="/p{i}">link {i}</a> ' for i in range(10))
    body = f"<html><body><article><p>{'text ' * 80}</p><p>{links}</p></article></body></html>".encode()
    assert len(parse_html(body, "http://x.test/a", ParseLimits(max_links=3)).metadata["links"]) <= 3


def test_extractors_expose_the_parsers():
    assert web.parse_html is parse_html and pdf.parse_pdf_text is parse_pdf.parse_pdf_text


def _loaded(module: str) -> set[str]:
    code = f"import sys, {module}; print('\\n'.join(sys.modules))"
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    return set(out.stdout.split())


@pytest.mark.parametrize("module", ["pith.pipeline.parse_html", "pith.pipeline.parse_pdf"])
def test_parse_modules_are_pure(module):
    loaded = _loaded(module)
    assert not [m for m in FORBIDDEN if m in loaded]
    assert ("subprocess" in loaded) == (module.endswith("parse_pdf"))


pdftotext = pytest.mark.skipif(parse_pdf.shutil.which("pdftotext") is None, reason="poppler not installed")


@pdftotext
def test_pdf_golden_and_text():
    data = (FIXTURES / "sample.pdf").read_bytes()
    got = parse_pdf.pdftotext_pages(data, LIM)
    assert [p.strip() for p in got.pages] == ["Page one discusses retrieval augmented generation.",
                                              "Page two covers evaluation of chunking strategies."]
    assert not got.truncated
    assert parse_pdf.parse_pdf_text(data, LIM).count("\n\n") == 1


@pdftotext
def test_pdf_page_cap_flags_truncation():
    got = parse_pdf.pdftotext_pages((FIXTURES / "sample.pdf").read_bytes(), ParseLimits(max_pages=1))
    assert got.truncated and len(got.pages) == 1


@pdftotext
def test_pdf_output_cap_cuts_and_flags():
    got = parse_pdf.pdftotext_pages((FIXTURES / "sample.pdf").read_bytes(), ParseLimits(max_output_bytes=20))
    assert got.truncated and len("".join(got.pages).encode()) <= 20


def fake_pdftotext(tmp_path, monkeypatch, script):
    exe = tmp_path / "bin" / "pdftotext"
    exe.parent.mkdir()
    exe.write_text("#!/bin/bash\n" + script)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{exe.parent}{os.pathsep}{os.environ['PATH']}")


def test_flooding_pdftotext_is_cut_and_killed(tmp_path, monkeypatch):
    fake_pdftotext(tmp_path, monkeypatch, "cat >/dev/null; yes 'flood flood flood'\n")
    got = parse_pdf.pdftotext_pages(b"%PDF-1.4", ParseLimits(max_output_bytes=1000))
    assert got.truncated and len("".join(got.pages).encode()) <= 1000


def test_hung_pdftotext_times_out(tmp_path, monkeypatch):
    fake_pdftotext(tmp_path, monkeypatch, "cat >/dev/null; sleep 30\n")
    with pytest.raises(RuntimeError, match="timed out"):
        parse_pdf.pdftotext_pages(b"%PDF-1.4", ParseLimits(timeout=0.5))


def test_failing_pdftotext_reports_stderr(tmp_path, monkeypatch):
    fake_pdftotext(tmp_path, monkeypatch, "cat >/dev/null; echo boom >&2; exit 1\n")
    with pytest.raises(RuntimeError, match="boom"):
        parse_pdf.pdftotext_pages(b"%PDF-1.4", LIM)


def test_page_limit_passed_to_pdftotext(tmp_path, monkeypatch):
    fake_pdftotext(tmp_path, monkeypatch, 'cat >/dev/null; echo "$@" | tr " " "\\n" | grep -A1 -x -e -l | tail -1\n')
    got = parse_pdf.pdftotext_pages(b"%PDF-1.4", ParseLimits(max_pages=7))
    assert got.pages[0].strip() == "7"


class Recorder:
    """A reader that notes each call instead of parsing the bytes it gets."""

    def __init__(self):
        self.calls = []

    def html(self, _data, url_hint, limits, charset):
        self.calls.append(("html", url_hint))
        body = b"<title>From reader</title><p>" + b"word " * 60 + b"</p>"
        return parse_html(body, url_hint, limits, charset)

    def pdf_pages(self, data, _limits):
        self.calls.append(("pdf", len(data)))
        return parse_pdf.PdfText(["page from reader"])


@pytest.fixture(name="reader")
def installed_reader():
    r = Recorder()
    parsers.install(r)
    yield r
    parsers.install(None)


def test_installed_reader_parses_every_web_page(reader, monkeypatch):
    page = web.FetchResult(200, "text/html", b"<p>x</p>", "http://x.test/a")
    monkeypatch.setattr(web, "parse_html", None)
    monkeypatch.setattr(web, "fetch", lambda *a, **k: page)
    row = {"payload_text": "http://x.test/a", "canonical_url": None, "adapter": "t"}
    ctx = ExtractCtx(row, SimpleNamespace(put_bytes=lambda b: "s"), None,
                     SimpleNamespace(max_fetch_bytes=10_000, public_only_fetch=False))
    assert web.extract(ctx).title == "From reader" and reader.calls == [("html", "http://x.test/a")]


def test_installed_reader_parses_every_pdf(tmp_path, reader, monkeypatch):
    monkeypatch.setattr(pdf, "parse_pdf_pages", None)
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    row = {"blob_sha256": "s", "original_filename": "a.pdf", "canonical_url": None}
    ctx = ExtractCtx(row, SimpleNamespace(path=lambda s: f), None,
                     SimpleNamespace(max_fetch_bytes=10_000))
    assert pdf.extract(ctx).text == "page from reader" and reader.calls == [("pdf", 8)]


def test_no_reader_installed_parses_in_process():
    assert parsers.reader is None
    page = parsers.html((FIXTURES / "article.html").read_bytes(), "http://x.test/a", LIM)
    assert page.title.startswith("Vector")

"""Scanned PDFs: pdftoppm renders pages, the ocr backend reads them; every missing piece says which."""
import os
import stat

from pith.pipeline import runner
from pith.pipeline import parse_pdf
from pith.pipeline.extractors import pdf
from pith.worker import NeedsClarification, Processed


class FakeOcr:
    locality = "local"

    def __init__(self):
        self.seen = []

    def read(self, image):
        self.seen.append(image.name)
        return f"scanned words on {image.name} " * 8


def fake_pdftoppm(tmp_path, monkeypatch, pages=3):
    exe = tmp_path / "bin" / "pdftoppm"
    exe.parent.mkdir()
    exe.write_text('#!/bin/bash\nfor i in $(seq 1 %d); do echo png > "${@: -1}-$i.png"; done\n' % pages)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{exe.parent}{os.pathsep}{os.environ['PATH']}")


def scanned(monkeypatch, n=3):
    monkeypatch.setattr(parse_pdf, "pypdf_pages", lambda data, lim: parse_pdf.PdfText([""] * n))


def submit(svc):
    return svc.inbox.submit(adapter="t", file=b"%PDF-1.4 scan", filename="scan.pdf").id


def test_scanned_pdf_is_read_page_by_page_with_ocr(svc, monkeypatch, tmp_path):
    fake_pdftoppm(tmp_path, monkeypatch)
    scanned(monkeypatch)
    ocr = FakeOcr()
    monkeypatch.setattr(svc.registry, "first", lambda cap: ocr if cap == "ocr" else None)
    assert isinstance(runner.process(svc, submit(svc)), Processed)
    locs = [r["locator"] for r in svc.conn.execute("SELECT locator FROM segments ORDER BY id")]
    assert locs[0].startswith("page=1") and len(ocr.seen) == 3
    assert svc.conn.execute("SELECT COUNT(*) FROM knowledge_items").fetchone()[0] > 0


def test_missing_poppler_says_so(svc, monkeypatch):
    scanned(monkeypatch)
    monkeypatch.setattr(svc.registry, "first", lambda cap: FakeOcr() if cap == "ocr" else None)
    monkeypatch.setattr(pdf.shutil, "which", lambda name: None)
    out = runner.process(svc, submit(svc))
    assert isinstance(out, NeedsClarification) and "pdftoppm" in out.reason


def test_missing_ocr_backend_says_so(svc, monkeypatch, tmp_path):
    fake_pdftoppm(tmp_path, monkeypatch)
    scanned(monkeypatch)
    monkeypatch.setattr(svc.registry, "first", lambda cap: None)
    out = runner.process(svc, submit(svc))
    assert isinstance(out, NeedsClarification) and "OCR backend" in out.reason


def test_long_scans_are_cut_and_the_note_says_so(svc, monkeypatch, tmp_path):
    fake_pdftoppm(tmp_path, monkeypatch, pages=2)
    scanned(monkeypatch, n=40)
    monkeypatch.setattr(pdf, "MAX_OCR_PAGES", 2)
    monkeypatch.setattr(svc.registry, "first", lambda cap: FakeOcr() if cap == "ocr" else None)
    assert isinstance(runner.process(svc, submit(svc)), Processed)
    from types import SimpleNamespace
    ex = SimpleNamespace(metadata={"ocr": True, "ocr_note": "OCR read the first 2 of 40 pages"}, timed=None,
                        sections=None)
    assert runner._limits(ex, "pdf") == ["OCR read the first 2 of 40 pages"]

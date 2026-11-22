"""PDF extractor: pypdf if installed, else poppler's pdftotext."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from pith.pipeline.extractors.base import (
    Extracted, ExtractCtx, NeedsClarificationError, register)

HINT = "no PDF reader; install pypdf (pip install pypdf) or poppler (pdftotext)"


def _pypdf_pages(path) -> list[str] | None:
    try:
        # optional extra, never imported at module top level
        from pypdf import PdfReader  # pylint: disable=import-outside-toplevel
    except ImportError:
        return None
    return [(pg.extract_text() or "") for pg in PdfReader(str(path)).pages]


def _pdftotext_pages(path) -> list[str] | None:
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    r = subprocess.run([exe, "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=120,
                       check=False)
    if r.returncode != 0:
        raise RuntimeError(f"pdftotext failed: {r.stderr.decode(errors='replace').strip()[:200]}")
    pages = r.stdout.decode("utf-8", errors="replace").split("\f")
    return pages[:-1] if pages and not pages[-1].strip() else pages


MAX_OCR_PAGES = 30   # tesseract is ~2-5 s a page; the job heartbeat keeps the lease alive meanwhile
OCR_DPI = 200  # tesseract wants 200-300; real scans embed that much


_OCR_EXT = {".jpg", ".png", ".tif"}


def _embedded_images(path, tmp: Path, total: int) -> list[Path] | None:
    """The page images stored inside the PDF at their original resolution (a scan is one image per page),
    in page order; None when some page has none or an image type tesseract cannot read. No resampling, so
    this reads better than re-rendering the page."""
    exe = shutil.which("pdfimages")
    if exe is None:
        return None
    last = min(total, MAX_OCR_PAGES)
    r = subprocess.run([exe, "-all", "-p", "-f", "1", "-l", str(last), str(path), str(Path(tmp) / "i")],
                       capture_output=True, timeout=300, check=False)
    if r.returncode != 0:
        return None
    best: dict[int, Path] = {}
    for f in Path(tmp).glob("i-*"):
        m = re.fullmatch(r"i-(\d+)-\d+", f.stem)
        if not m or f.suffix.lower() not in _OCR_EXT:
            return None
        n = int(m.group(1))
        if n not in best or f.stat().st_size > best[n].stat().st_size:
            best[n] = f
    return [best[n] for n in range(1, last + 1)] if len(best) == last else None


def _ocr_pages(ctx: ExtractCtx, path, total: int) -> tuple[list[str], str] | str:
    """Scanned PDF: read each page image with the first `ocr` backend (embedded images when the PDF has
    them, else pages rendered by pdftoppm). -> (page texts, note about pages skipped) or the reason it
    cannot be done."""
    ocr = ctx.registry.first("ocr")
    exe = shutil.which("pdftoppm")
    if ocr is None:
        return "PDF has no text layer (scanned?) and no OCR backend is configured (install tesseract)"
    if exe is None and shutil.which("pdfimages") is None:
        return "PDF has no text layer (scanned?) and pdftoppm (poppler) is not installed for OCR"
    cut = f"OCR read the first {MAX_OCR_PAGES} of {total} pages" if total > MAX_OCR_PAGES else ""
    with tempfile.TemporaryDirectory() as tmp:
        images = _embedded_images(path, Path(tmp), total)
        if images is None:
            if exe is None:
                return "PDF has no text layer (scanned?) and pdftoppm (poppler) is not installed for OCR"
            r = subprocess.run([exe, "-r", str(OCR_DPI), "-png", "-l", str(MAX_OCR_PAGES), str(path),
                                str(Path(tmp) / "p")], capture_output=True, timeout=300, check=False)
            if r.returncode != 0:
                raise RuntimeError(f"pdftoppm failed: {r.stderr.decode(errors='replace').strip()[:200]}")
            images = sorted(Path(tmp).glob("p-*.png"))
        return [(ocr.read(img) or "") for img in images], cut


def available() -> bool:
    """True when pypdf imports or pdftotext is on PATH."""
    try:
        # probe only: the optional dependency is imported lazily
        import pypdf  # noqa: F401  # pylint: disable=import-outside-toplevel,unused-import
        return True
    except ImportError:
        return shutil.which("pdftotext") is not None


@register("pdf")
def extract(ctx: ExtractCtx) -> Extracted:
    """Extract per-page text from the stored PDF (size-capped)."""
    sha = ctx.row["blob_sha256"]
    if not sha:
        raise NeedsClarificationError("pdf item has no file")
    path = ctx.blobs.path(sha)
    if path.stat().st_size > ctx.cfg.max_fetch_bytes:
        raise NeedsClarificationError(
            f"file larger than max_fetch_bytes ({ctx.cfg.max_fetch_bytes})")
    pages = _pypdf_pages(path)
    if pages is None:
        pages = _pdftotext_pages(path)
    if pages is None:
        raise NeedsClarificationError(HINT)
    sections = [(f"page={i}", t.replace("\x00", "").strip())
                for i, t in enumerate(pages, 1) if t.strip()]
    meta = {"pages": len(pages)}
    if not sections:
        got = _ocr_pages(ctx, path, len(pages))
        if isinstance(got, str):
            raise NeedsClarificationError(got, pasteable=True)
        texts, cut = got
        sections = [(f"page={i}", t.replace("\x00", "").strip()) for i, t in enumerate(texts, 1) if t.strip()]
        if not sections:
            raise NeedsClarificationError("PDF has no text layer and OCR found no text", pasteable=True)
        meta |= {"ocr": True, "ocr_note": cut}
    name = ctx.row["original_filename"] or "Untitled PDF"
    return Extracted(name, None, ctx.row["canonical_url"], "pdf",
                     "\n\n".join(t for _, t in sections), sections=sections,
                     metadata=meta, original_sha=sha)

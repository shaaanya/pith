"""PDF extractor: pypdf if installed, else poppler's pdftotext."""
from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from pith import procs
from pith.domain import dates
from pith.pipeline import parsers
from pith.pipeline.extractors.base import (
    Extracted, ExtractCtx, NeedsClarificationError, register)
from pith.pipeline.parse_limits import ParseLimits
from pith.pipeline.pdf_images import image_heavy_pages
from pith.pipeline.parse_pdf import (  # pylint: disable=unused-import
    NO_READER, parse_pdf_pages, parse_pdf_text)

HINT = NO_READER
LIMITS = ParseLimits()


MAX_OCR_PAGES = 30   # tesseract is ~2-5 s a page; the job heartbeat keeps the lease alive meanwhile
OCR_DPI = 200  # tesseract wants 200-300; real scans embed that much
LOW_TEXT_CHARS = 40  # a page with less text than this is mostly picture: a candidate for vision later


_OCR_EXT = {".jpg", ".png", ".tif"}


def _embedded_images(path, tmp: Path, total: int) -> list[Path] | None:
    """The page images stored inside the PDF at their original resolution (a scan is one image per page),
    in page order; None when some page has none or an image type tesseract cannot read. No resampling, so
    this reads better than re-rendering the page."""
    exe = shutil.which("pdfimages")
    if exe is None:
        return None
    last = min(total, MAX_OCR_PAGES)
    r = procs.run([exe, "-all", "-p", "-f", "1", "-l", str(last), str(path), str(Path(tmp) / "i")],
                  timeout=300, text=False)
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
            r = procs.run([exe, "-r", str(OCR_DPI), "-png", "-l", str(MAX_OCR_PAGES), str(path),
                           str(Path(tmp) / "p")], timeout=300, text=False)
            if r.returncode != 0:
                raise RuntimeError(f"pdftoppm failed: {r.stderr.decode(errors='replace').strip()[:200]}")
            images = sorted(Path(tmp).glob("p-*.png"))
        return [(ocr.read(img) or "") for img in images], cut


def _with_tables(sections: list[tuple[str, str]], tables: list[tuple[int, str]]) -> list[tuple[str, str]]:
    """Each table as its own section `page=N;table=K` right after its page, so `page=N` still resolves."""
    by_page: dict[int, list[str]] = {}
    for n, t in tables:
        by_page.setdefault(n, []).append(t)
    out = []
    for loc, text in sections:
        out.append((loc, text))
        n = int(loc.removeprefix("page="))
        out += [(f"{loc};table={k}", t) for k, t in enumerate(by_page.get(n, []), 1)]
    return out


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
    got = parsers.pdf_pages(path.read_bytes(), LIMITS)
    if got is None:
        raise NeedsClarificationError(HINT)
    pages = got.pages
    sections = [(f"page={i}", t.replace("\x00", "").strip())
                for i, t in enumerate(pages, 1) if t.strip()]
    meta = {"pages": len(pages)} | ({"truncated": True} if got.truncated else {})
    if sections:
        low = [i for i, t in enumerate(pages, 1) if len(t.strip()) < LOW_TEXT_CHARS]
        meta |= {"low_text_pages": low} if low else {}
        heavy = image_heavy_pages(path, LIMITS.max_pages) if parsers.reader is None else []
        meta |= {"image_heavy_pages": heavy} if heavy else {}
        sections = _with_tables(sections, got.tables)
    declared = got.info or {}
    meta["dates"] = dates.pack(dates.make(declared.get("created"), "pdf:CreationDate"),
                               dates.make(declared.get("modified"), "pdf:ModDate"))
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

"""Pure PDF text parsing: bytes in, page texts out. No network, no home, no config, no env; the only
subprocess is the pdftotext wrapper below, fed through stdin and cut at the limits."""
from __future__ import annotations

import io
import shutil
import subprocess
from dataclasses import dataclass, field

from pith import procs
from pith.pipeline.parse_limits import ParseLimits
from pith.pipeline.pdf_tables import find_tables

MAX_TABLE_BYTES = 500_000  # keeps the wire answer small however many tables a document has
NO_READER = "no PDF reader; install pypdf (pip install pypdf) or poppler (pdftotext)"


@dataclass
class PdfText:
    """Page texts, whether a limit cut the document short, and the tables found in the page layout as
    (page number, table text) in page order."""

    pages: list[str]
    truncated: bool = False
    tables: list[tuple[int, str]] = field(default_factory=list)
    info: dict | None = None  # raw document info the file declares: {"created": ..., "modified": ...}


def _fit(pages: list[str], limits: ParseLimits) -> PdfText:
    """Keep pages while the UTF-8 total stays within max_output_bytes."""
    kept, left = [], limits.max_output_bytes
    for t in pages:
        raw = t.encode("utf-8")
        if len(raw) > left:
            kept.append(raw[:left].decode("utf-8", errors="ignore"))
            return PdfText(kept, True)
        kept.append(t)
        left -= len(raw)
    return PdfText(kept)


def pypdf_pages(data: bytes, limits: ParseLimits) -> PdfText | None:
    """Per-page text via pypdf; None when it is not installed."""
    try:
        # optional extra, never imported at module top level
        from pypdf import PdfReader  # pylint: disable=import-outside-toplevel
    except ImportError:
        return None
    reader = PdfReader(io.BytesIO(data))
    pages = reader.pages
    n = min(len(pages), limits.max_pages)
    out = _fit([(pages[i].extract_text() or "") for i in range(n)], limits)
    out.truncated = out.truncated or len(pages) > limits.max_pages
    out.info = _declared_dates(reader)
    return out


def _declared_dates(reader) -> dict | None:
    """The raw /CreationDate and /ModDate strings of the document info; None when unreadable or absent."""
    try:
        meta = reader.metadata
        got = {"created": meta.get("/CreationDate"), "modified": meta.get("/ModDate")} if meta else {}
    except Exception:  # pylint: disable=broad-exception-caught  # damaged info must not fail the read
        return None
    got = {k: str(v) for k, v in got.items() if v}
    return got or None


def _run_pdftotext(exe: str, data: bytes, limits: ParseLimits, layout: bool = False) -> tuple[bytes, bool]:
    """Run pdftotext on stdin -> (stdout cut at the byte cap, whether it was cut); the child is killed on
    overflow or timeout."""
    try:
        r = procs.run([exe, "-enc", "UTF-8", *(["-layout"] if layout else []), "-l", str(limits.max_pages), "-", "-"],
                      stdin=data,
                      timeout=limits.timeout, max_output=limits.max_output_bytes, text=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError("pdftotext timed out") from None
    if r.returncode != 0 and not r.truncated:
        raise RuntimeError(f"pdftotext failed: {r.stderr[:2000].decode(errors='replace').strip()[:200]}")
    return r.stdout, r.truncated


def pdftotext_pages(data: bytes, limits: ParseLimits) -> PdfText | None:
    """Per-page text via poppler's pdftotext (first max_pages pages); None when it is not on PATH."""
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    out, cut = _run_pdftotext(exe, data, limits)
    pages = out.decode("utf-8", errors="replace").split("\f")
    pages = pages[:-1] if pages and not pages[-1].strip() else pages
    return PdfText(pages, cut or len(pages) >= limits.max_pages)


def layout_tables(data: bytes, limits: ParseLimits) -> list[tuple[int, str]]:
    """Tables read from `pdftotext -layout` (plain mode splits a table column by column and layout mode
    interleaves two-column prose, so the page text stays plain and only tables come from here). Empty when
    pdftotext is missing or the layout run fails: the plain text is then all there is."""
    exe = shutil.which("pdftotext")
    if not exe:
        return []
    try:
        out, _ = _run_pdftotext(exe, data, limits, layout=True)
    except (RuntimeError, OSError):
        return []
    found, left = [], MAX_TABLE_BYTES
    for n, page in enumerate(out.decode("utf-8", errors="replace").split("\f"), 1):
        for t in find_tables(page):
            left -= len(t.encode("utf-8"))
            if left < 0:
                return found
            found.append((n, t))
    return found


def parse_pdf_pages(data: bytes, limits: ParseLimits) -> PdfText | None:
    """Pages from pypdf, else pdftotext, plus layout tables; None when neither reader exists."""
    got = pypdf_pages(data, limits) or pdftotext_pages(data, limits)
    if got is not None and any(p.strip() for p in got.pages):
        got.tables = layout_tables(data, limits)
    return got


def parse_pdf_text(data: bytes, limits: ParseLimits) -> str:
    """The whole document's text, pages joined by a blank line; RuntimeError when no reader exists."""
    got = parse_pdf_pages(data, limits)
    if got is None:
        raise RuntimeError(NO_READER)
    return "\n\n".join(t.replace("\x00", "").strip() for t in got.pages if t.strip())

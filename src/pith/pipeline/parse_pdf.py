"""Pure PDF text parsing: bytes in, page texts out. No network, no home, no config, no env; the only
subprocess is the pdftotext wrapper below, fed through stdin and cut at the limits."""
from __future__ import annotations

import io
import shutil
import subprocess
import threading
from dataclasses import dataclass

from pith.pipeline.parse_limits import ParseLimits

NO_READER = "no PDF reader; install pypdf (pip install pypdf) or poppler (pdftotext)"


@dataclass
class PdfText:
    """Page texts plus whether a limit cut the document short."""

    pages: list[str]
    truncated: bool = False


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
    pages = PdfReader(io.BytesIO(data)).pages
    n = min(len(pages), limits.max_pages)
    out = _fit([(pages[i].extract_text() or "") for i in range(n)], limits)
    out.truncated = out.truncated or len(pages) > limits.max_pages
    return out


def _run_pdftotext(exe: str, data: bytes, limits: ParseLimits) -> tuple[bytes, bool]:
    """Run pdftotext on stdin -> (stdout cut at the byte cap, whether it was cut); the child is killed on
    overflow or timeout."""
    p = subprocess.Popen(  # pylint: disable=consider-using-with
        [exe, "-enc", "UTF-8", "-l", str(limits.max_pages), "-", "-"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    timed_out = threading.Event()

    def stop():
        timed_out.set()
        p.kill()

    def feed():
        try:
            p.stdin.write(data)
        except OSError:
            pass
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass

    err: list[bytes] = []

    def drain():
        err.append(p.stderr.read(2000))
        while p.stderr.read(65536):
            pass

    timer = threading.Timer(limits.timeout, stop)
    workers = [threading.Thread(target=feed, daemon=True), threading.Thread(target=drain, daemon=True)]
    timer.start()
    for w in workers:
        w.start()
    out = p.stdout.read(limits.max_output_bytes + 1)
    cut = len(out) > limits.max_output_bytes
    if cut:
        p.kill()
    code = p.wait()
    timer.cancel()
    for w in workers:
        w.join(timeout=5)
    p.stdout.close()
    p.stderr.close()
    if timed_out.is_set():
        raise RuntimeError("pdftotext timed out")
    if code != 0 and not cut:
        head = (err[0] if err else b"").decode(errors="replace").strip()[:200]
        raise RuntimeError(f"pdftotext failed: {head}")
    return out[:limits.max_output_bytes], cut


def pdftotext_pages(data: bytes, limits: ParseLimits) -> PdfText | None:
    """Per-page text via poppler's pdftotext (first max_pages pages); None when it is not on PATH."""
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    out, cut = _run_pdftotext(exe, data, limits)
    pages = out.decode("utf-8", errors="replace").split("\f")
    pages = pages[:-1] if pages and not pages[-1].strip() else pages
    return PdfText(pages, cut or len(pages) >= limits.max_pages)


def parse_pdf_pages(data: bytes, limits: ParseLimits) -> PdfText | None:
    """Pages from pypdf, else pdftotext; None when neither reader exists."""
    return pypdf_pages(data, limits) or pdftotext_pages(data, limits)


def parse_pdf_text(data: bytes, limits: ParseLimits) -> str:
    """The whole document's text, pages joined by a blank line; RuntimeError when no reader exists."""
    got = parse_pdf_pages(data, limits)
    if got is None:
        raise RuntimeError(NO_READER)
    return "\n\n".join(t.replace("\x00", "").strip() for t in got.pages if t.strip())

"""The one place extractors hand fetched or uploaded bytes to a parser.

Parsing runs in this process by default. `install(reader)` sends every extractor's parsing to another
reader instead (for example one running in a separate, resource-limited process)."""
from __future__ import annotations

from typing import Protocol

from pith.pipeline.parse_html import ParsedPage, parse_html
from pith.pipeline.parse_limits import ParseLimits
from pith.pipeline.parse_pdf import PdfText, parse_pdf_pages


class Reader(Protocol):
    """Same signatures as the in-process parsers."""

    def html(self, data: bytes, url_hint: str, limits: ParseLimits, charset: str | None) -> ParsedPage:
        """Main content of an HTML page."""

    def pdf_pages(self, data: bytes, limits: ParseLimits) -> PdfText | None:
        """Page texts of a PDF; None when no reader exists."""


reader: Reader | None = None  # pylint: disable=invalid-name  # process-wide hook, see install


def install(r: Reader | None) -> None:
    """Parse with `r` from now on; None restores in-process parsing."""
    global reader  # pylint: disable=global-statement  # process-wide hook
    reader = r


def html(data: bytes, url_hint: str, limits: ParseLimits, charset: str | None = None) -> ParsedPage:
    """Main content of an HTML page, parsed by the installed reader or in-process."""
    if reader is not None:
        return reader.html(data, url_hint, limits, charset)
    return parse_html(data, url_hint, limits, charset)


def pdf_pages(data: bytes, limits: ParseLimits) -> PdfText | None:
    """Page texts of a PDF, parsed by the installed reader or in-process."""
    if reader is not None:
        return reader.pdf_pages(data, limits)
    return parse_pdf_pages(data, limits)

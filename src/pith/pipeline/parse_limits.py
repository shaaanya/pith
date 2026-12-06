"""Caps shared by the pure parsers (bytes in, text out); a cut result is flagged, never a crash."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ParseLimits:
    """max_pages: PDF pages read. max_output_bytes: PDF text kept. timeout: seconds for pdftotext.
    max_text_chars / max_links: web page text and link list kept."""

    max_pages: int = 2000
    max_output_bytes: int = 50_000_000
    timeout: float = 120.0
    max_text_chars: int = 5_000_000
    max_links: int = 200

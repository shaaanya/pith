"""Extractor registry and the value types extractors exchange."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pith.providers.ports import TimedText

if TYPE_CHECKING:  # annotations only: avoids import cycles
    from pith.config import Config
    from pith.providers.registry import Registry
    from pith.store.blobs import BlobStore


class NeedsClarificationError(Exception):
    """The item cannot be extracted as is; the user must supply or fix something."""

    def __init__(self, reason: str, pasteable: bool = False):
        super().__init__(reason)
        self.reason = reason
        # True only when text the user pastes can actually solve the problem
        self.pasteable = pasteable


class RateLimited(RuntimeError):
    """A login wall or rate limit that may pass: the job is retried later, unless the user already
    pasted the content (the runner then uses the paste)."""


@dataclass(frozen=True)
class Still:
    """One picture kept from a video: where it is, the JPEG itself, and what the video said or showed
    then. `origin` says where the caption came from: "ocr" (text on screen), "speech", or "" (none).
    `kind` is "step" (one of several ordered pictures) or "cover" (the single reminder picture)."""

    t: float
    jpeg: bytes
    caption: str = ""
    origin: str = ""
    kind: str = "step"


@dataclass
class Extracted:  # pylint: disable=too-many-instance-attributes  # flat record
    """Result of extraction: text plus provenance fields."""

    title: str | None
    author: str | None
    url: str | None
    content_type: str
    text: str
    timed: list[TimedText] | None = None
    sections: list[tuple[str, str]] | None = None  # (locator, text), chunked independently
    metadata: dict = field(default_factory=dict)
    original_sha: str | None = None
    extractor: str | None = None  # defaults to the content type
    stills: list[Still] = field(default_factory=list)


@dataclass
class ExtractCtx:
    """What an extractor gets: the inbox row and the shared services."""

    row: sqlite3.Row  # inbox_items row
    blobs: BlobStore
    registry: Registry
    cfg: Config


EXTRACTORS: dict[str, Callable[[ExtractCtx], Extracted]] = {}


def register(*content_types: str):
    """Decorator registering an extractor for the given content types."""

    def deco(fn):
        for ct in content_types:
            EXTRACTORS[ct] = fn
        return fn
    return deco

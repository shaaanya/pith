"""Router: which connector, if any, claims an event, and the payload it gets.

A selector is one predicate over (value, event); a connector's `match` holds named selectors that
must all hold. `predicate = "module:callable"` extends the set from the user's own code.
"""
from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatchcase
from urllib.parse import urlsplit

from pith.config import ConfigError
from pith.domain.urls import canonicalize_url

from .ports import DEFAULT_ADAPTERS, Event


@dataclass(frozen=True)
class Connector:  # pylint: disable=too-many-instance-attributes  # flat record
    """One configured connector."""

    name: str
    spec: dict
    adapters: frozenset[str]
    match: dict
    attempts: int
    timeout: int
    on: str = "submitted"


@dataclass(frozen=True)
class Route:
    """A match: the connector and what it receives (the text with any prefix removed)."""

    connector: Connector
    payload: str | None


def _first_token(text: str | None) -> tuple[str, str]:
    parts = (text or "").strip().split(None, 1)
    return (parts[0], parts[1].strip() if len(parts) > 1 else "") if parts else ("", "")


def _url_glob(pattern: str, event: Event) -> bool:
    if not event.url:
        return False
    parts = urlsplit(canonicalize_url(event.url))
    return fnmatchcase((parts.netloc + parts.path).lower(), pattern.lower())


def _prefix_payload(want: object, event: Event) -> str | None:
    """What the connector receives when `want` opens the text (the rest of it) or the context
    (chat adapters split `job: <link>` into the link as text and the message as context: the text
    is then the payload). None when the prefix is not there or nothing would be left to hand over."""
    want = str(want).casefold()
    head, rest = _first_token(event.text)
    if head.casefold() == want and rest:
        return rest
    if _first_token(event.context)[0].casefold() == want and (event.text or "").strip():
        return event.text.strip()
    return None


SELECTORS: dict[str, Callable[[object, Event], bool]] = {
    "prefix": lambda want, e: _prefix_payload(want, e) is not None,
    "url": _url_glob,
    "platform": lambda want, e: e.platform == want,
    "kind": lambda want, e: e.kind == want,
}


def _predicate(path: str) -> Callable[[Event], bool]:
    module, _, attr = path.partition(":")
    try:
        return getattr(importlib.import_module(module), attr)
    except (ImportError, AttributeError, ValueError) as e:
        raise ConfigError(f"connector predicate {path!r} cannot be loaded: {e}") from e


class Router:
    """First connector, in config order, whose adapter list and selectors all hold."""

    def __init__(self, connectors: list[Connector]):
        self.connectors = list(connectors)
        self._predicates = {c.name: _predicate(c.match["predicate"]) for c in connectors
                            if "predicate" in c.match}

    @classmethod
    def from_config(cls, cfg) -> Router:
        """Build from `cfg.connectors` (already validated by the config loader)."""
        return cls([Connector(
            name=s["name"], spec=s, on=s["on"], match=dict(s.get("match", {})),
            adapters=frozenset(s["adapters"]) if "adapters" in s else DEFAULT_ADAPTERS,
            attempts=s["attempts"], timeout=s["timeout"]) for s in cfg.connectors])

    def get(self, name: str) -> Connector:
        """The connector called `name`; KeyError when the config no longer has it."""
        for c in self.connectors:
            if c.name == name:
                return c
        raise KeyError(name)

    def route(self, event: Event) -> Route | None:
        """The first matching connector, or None."""
        if event.child:
            return None
        for c in self.connectors:
            if c.on == event.name and event.adapter in c.adapters and self._holds(c, event):
                payload = (_prefix_payload(c.match["prefix"], event) if "prefix" in c.match
                           else event.text)
                return Route(c, payload)
        return None

    def _holds(self, c: Connector, event: Event) -> bool:
        for key, want in c.match.items():
            if key == "predicate":
                if not self._predicates[c.name](event):
                    return False
            elif not SELECTORS[key](want, event):
                return False
        return True

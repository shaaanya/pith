"""The only surface the core knows about connectors: events in, envelopes out, a result back.

Pure types, no I/O. Concrete transports live next to this module and are looked up through
`registry`; nothing in `inbox` or `worker` imports one.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Protocol

# adapters whose text is written by other people: a connector only fires for them when it says so
KNOWN_ADAPTERS = frozenset({"telegram", "telegram_export", "imap", "http", "fs", "cli", "dashboard"})
DEFAULT_ADAPTERS = frozenset({"telegram", "http", "cli", "dashboard"})
MATCH_KEYS = frozenset({"prefix", "url", "platform", "kind", "predicate"})
EVENTS = frozenset({"submitted"})  # phase 1: one hook point
ENVELOPE_VERSION = 1


@dataclass(frozen=True)
class Event:  # pylint: disable=too-many-instance-attributes  # flat record
    """A named moment in Pith, as a selector sees it."""

    name: str
    adapter: str
    kind: str  # "url" | "text" | "file"
    text: str | None
    url: str | None
    platform: str | None
    child: bool = False  # made from a split, zip or attachment: never routed
    context: str | None = None  # the user's own words sent with the item (chat adapters put them here)


@dataclass(frozen=True)
class Envelope:  # pylint: disable=too-many-instance-attributes  # the wire contract
    """What a plugin receives (versioned JSON on stdin for the command transport)."""

    v: int
    event: str
    delivery_id: str
    connector: str
    adapter: str
    platform: str | None
    kind: str
    text: str | None
    url: str | None
    user_context: str | None
    file: str | None  # absolute path of the stored blob for a file submission
    submitted_at: str

    def to_json(self) -> str:
        """The envelope as one JSON object."""
        return json.dumps(asdict(self), ensure_ascii=False)


@dataclass(frozen=True)
class Delivery:
    """What a transport reports: ok or failed, a short reason, optional data (stored, not read)."""

    status: str  # "ok" | "failed"
    detail: str = ""
    data: dict | None = None


class Transport(Protocol):
    """One method. Everything else about how a plugin is reached stays inside the implementation."""

    @classmethod
    def from_spec(cls, spec: dict) -> Transport:
        """Build from the connector's config table; raise ConfigError for a bad one."""

    def deliver(self, env: Envelope) -> Delivery:
        """Hand the envelope over and report. Must not raise for an ordinary failure."""

"""Opt-in Telegram reminders (`[channels.telegram] reminders = true`).

The bot's poll loop calls `Reminders.check()`; about once a minute it sends one calm message per
reminder whose date has come and that was not brought back yet, then stamps `reminded_at`. A
reminder whose message could not be sent stays unstamped and is tried again on the next check."""
from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable

from pith.domain.display import clip, display_title, plain
from pith.store import reminders

EVERY = 60.0


def message(row: dict) -> str:
    """The text for one `reminders.due()` row: what it is, then the source link when it has one."""
    title = display_title(row.get("title") or "a note", 120).rstrip(" .")
    if row["kind"] == "entry":
        head = f"You asked to see this today: “{clip(plain(row['text']), 200)}”, from {title}."
    else:
        head = f"You asked to see this today: {title}."
    url = row.get("url") or ""
    return f"{head}\n{url}" if url.startswith(("https://", "http://")) else head


class Reminders:
    """Sends due reminders through `send(text) -> bool` (True once at least one chat got it)."""

    def __init__(self, conn, send: Callable[[str], bool], every: float = EVERY,
                 clock: Callable[[], float] = time.monotonic):
        self.conn, self.send, self.every, self.clock = conn, send, every, clock
        self.last: float | None = None

    def check(self, now: dt.datetime | None = None) -> int:
        """`send_due()` when a minute has passed since the last check, else 0."""
        t = self.clock()
        if self.last is not None and t - self.last < self.every:
            return 0
        self.last = t
        return self.send_due(now)

    def send_due(self, now: dt.datetime | None = None) -> int:
        """Send every due reminder not brought back yet and stamp it; returns how many were sent."""
        n = 0
        for row in reminders.due(self.conn, now):
            if not row["reminded_at"] and self.send(message(row)):
                reminders.mark_sent(self.conn, row, now)
                n += 1
        return n

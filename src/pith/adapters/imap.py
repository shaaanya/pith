"""IMAP channel: mail you file into one folder of YOUR OWN mailbox becomes inbox items.

Config `[channels.imap]` (enabled = true): host, user, folder (default "Pith"), port, ssl (default true),
interval (seconds, default 60), max_size (bytes), first_run_limit (default 20). The password is read from
PITH_IMAP_PASSWORD or <home>/imap_password, never from config.toml, and never appears in an error.

Read-only by construction: the folder is opened with EXAMINE and messages are fetched with BODY.PEEK, so
nothing is marked read, moved or deleted. Each new message is submitted as an `.eml` file (its attachments
then become their own items, see Inbox.submit). Only UIDs above the last one seen are submitted, and a
changed UIDVALIDITY restarts from the newest `first_run_limit` messages (content dedupe catches repeats).
The default folder is not INBOX on purpose: file or forward what you want kept, so newsletters and private
mail are never read by a remote model by accident. The only network peer is your mail server."""
from __future__ import annotations

import imaplib
import os
import re
import ssl
from pathlib import Path

from pith.adapters.base import ChannelState

NAME = "imap"
_SIZE = re.compile(rb"RFC822\.SIZE (\d+)")
_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def load_password(cfg, env=os.environ) -> str:
    """PITH_IMAP_PASSWORD, else <home>/imap_password; ValueError when neither is set."""
    pw = (env.get("PITH_IMAP_PASSWORD") or "").strip()
    if not pw:
        try:
            pw = (Path(cfg.home) / "imap_password").read_text("utf-8").strip()
        except OSError:
            pw = ""
    if not pw:
        raise ValueError(f"no IMAP password: set PITH_IMAP_PASSWORD or put it in "
                         f"{Path(cfg.home) / 'imap_password'}")
    return pw


def mailbox(folder: str) -> str:
    """`folder` as an IMAP command argument: imaplib does not quote names that need it."""
    if not re.search(r'[\s"\\(){%*\]]', folder):
        return folder
    return _quoted(folder, '"')


def _quoted(text: str, around: str = "") -> str:
    return around + text.replace("\\", "\\\\").replace('"', '\\"') + around


def scrub(error: Exception, password: str) -> str:
    """The error text, short and without the password, raw or as quoted on the wire."""
    return str(error).replace(_quoted(password), "***").replace(password, "***")[:200]


def close(conn) -> None:
    """Log out; a connection that is already broken is not an error."""
    try:
        conn.logout()
    except (imaplib.IMAP4.error, OSError):
        pass


class ImapChannel:
    """Polls one folder and submits messages newer than the last one seen."""

    name = NAME

    def __init__(self, svc, section: dict, connect=None, password: str | None = None):
        """`connect` (tests): callable returning an imaplib-like object. Nothing can fail here: a missing
        password or bad value is a recorded `last_error` that fixes itself once corrected."""
        self.svc, self.inbox, self.section = svc, svc.inbox, section
        self.interval = float(section.get("interval", 60))
        self.state, self._connect, self._password = ChannelState(svc.conn, NAME), connect, password

    def open_connection(self, password: str):
        """A logged-in connection to the configured server; plain text only to this machine."""
        sec = self.section
        host, tls = str(sec.get("host", "")), sec.get("ssl", True) is not False
        if not host or not sec.get("user"):
            raise ValueError("channels.imap needs host and user")
        if not tls and host not in _LOOPBACK:
            raise ValueError("refusing a plain-text IMAP login over the network: use ssl = true")
        if self._connect:
            return self._connect()
        port = int(sec.get("port", 993 if tls else 143))
        conn = (imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=30) if tls
                else imaplib.IMAP4(host, port, timeout=30))
        try:
            conn.login(str(sec["user"]), password)
        except (imaplib.IMAP4.error, OSError):
            close(conn)
            raise
        return conn

    def poll(self) -> int:
        """One pass; returns how many messages were submitted."""
        password = self._password or load_password(self.svc.cfg)
        try:
            return self._poll(password)
        except (imaplib.IMAP4.error, OSError) as e:
            raise RuntimeError(scrub(e, password)) from None

    def _poll(self, password: str) -> int:
        sec = self.section
        conn = self.open_connection(password)
        try:
            folder = str(sec.get("folder", "Pith"))
            typ, _ = conn.select(mailbox(folder), readonly=True)  # EXAMINE: flags untouched
            if typ != "OK":
                raise RuntimeError(f"cannot open folder {folder!r}")
            validity = (conn.response("UIDVALIDITY")[1] or [b"0"])[0].decode()
            _, found = conn.uid("SEARCH", None, "ALL")
            uids = sorted(int(x) for x in (found[0] or b"").split())
            last = self.state.get("last_uid")
            if last is None or self.state.get("uidvalidity") != validity:
                uids = uids[-int(sec.get("first_run_limit", 20)):]
                last = "0"
            new = [u for u in uids if u > int(last)]  # a `n:*` search always returns the top UID: filter here
            self.state.set("uidvalidity", validity)
            return self._take(conn, new, validity)
        finally:
            close(conn)

    def _take(self, conn, uids: list[int], validity: str) -> int:
        limit = int(self.section.get("max_size", self.svc.cfg.max_fetch_bytes))
        done = 0
        for uid in uids:
            _, head = conn.uid("FETCH", str(uid), "(RFC822.SIZE)")
            size = _SIZE.search(b" ".join(x if isinstance(x, bytes) else x[0] for x in head or []))
            if size and int(size.group(1)) <= limit:
                _, data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
                raw = next((x[1] for x in data or [] if isinstance(x, tuple)), b"")
                if raw:
                    self.inbox.submit(adapter=NAME, file=bytes(raw), filename=f"mail-{uid}.eml",
                                      platform="email", external_id=f"{validity}:{uid}")
                    done += 1
            self.state.set("last_uid", str(uid))  # progress survives a crash; too-big mail is skipped
        if self.state.get("last_uid") is None:
            self.state.set("last_uid", "0")
        return done

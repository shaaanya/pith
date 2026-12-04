"""IMAP channel against an injected fake server: read-only, only new UIDs, no secrets in errors."""
import imaplib

import pytest

from pith.adapters.imap import ImapChannel

EML = b"From: a@b.test\r\nSubject: Hello %d\r\n\r\nbody %d\r\n"


class FakeImap:
    def __init__(self, uids, validity=b"7", size=100):
        self.uids, self.validity, self.size = uids, validity, size
        self.log, self.selected_readonly, self.closed = [], None, False

    def select(self, folder, readonly=False):
        self.selected_readonly = readonly
        self.log.append(("select", folder))
        return "OK", [b"1"]

    def response(self, name):
        return name, [self.validity]

    def uid(self, cmd, *args):
        self.log.append((cmd, *args))
        if cmd == "SEARCH":
            return "OK", [" ".join(map(str, self.uids)).encode()]
        u = int(args[0])
        if "RFC822.SIZE" in args[1]:
            return "OK", [b"%d (UID %d RFC822.SIZE %d)" % (u, u, self.size)]
        return "OK", [(b"%d (BODY[] {10}" % u, EML % (u, u)), b")"]

    def logout(self):
        self.closed = True


def channel(svc, fake, **section):
    sec = {"host": "mail.example", "user": "me", **section}
    return ImapChannel(svc, sec, connect=lambda: fake, password="s3cret")


def names(svc):
    return [r[0] for r in svc.conn.execute("SELECT original_filename FROM inbox_items ORDER BY submitted_at")]


def test_first_run_takes_only_the_newest_messages_and_reads_nothing_it_should_not(svc):
    fake = FakeImap(list(range(1, 31)))
    assert channel(svc, fake, first_run_limit=3).poll() == 3
    assert names(svc) == ["mail-28.eml", "mail-29.eml", "mail-30.eml"]
    assert fake.selected_readonly is True and fake.closed  # EXAMINE, and logged out
    assert all("PEEK" in a[2] for a in fake.log if a[0] == "FETCH" and "BODY" in a[2])  # never marks mail read
    assert svc.conn.execute("SELECT platform FROM inbox_items").fetchone()[0] == "email"


def test_only_uids_above_the_last_are_submitted_and_the_top_uid_is_not_resent(svc):
    ch = channel(svc, FakeImap([1, 2, 3]))
    assert ch.poll() == 3
    assert ch.poll() == 0  # nothing new: the search still returns UID 3, the filter drops it
    assert channel(svc, FakeImap([1, 2, 3, 4, 5])).poll() == 2
    assert len(names(svc)) == 5


def test_uidvalidity_reset_starts_over_without_duplicating_content(svc):
    channel(svc, FakeImap([1, 2])).poll()
    assert channel(svc, FakeImap([1, 2], validity=b"99")).poll() == 2  # new validity: seen again...
    assert svc.conn.execute("SELECT COUNT(*) FROM inbox_items WHERE duplicate_of IS NULL").fetchone()[0] == 2  # ...but folded


def test_oversized_mail_is_skipped_once_not_retried(svc):
    ch = channel(svc, FakeImap([1], size=10_000), max_size=500)
    assert ch.poll() == 0 and ch.poll() == 0 and names(svc) == []


def test_plain_text_login_over_the_network_is_refused(svc):
    with pytest.raises(ValueError, match="plain-text"):
        ImapChannel(svc, {"host": "mail.example", "user": "me", "ssl": False}, password="x").poll()


def test_errors_never_contain_the_password(svc):
    def boom():
        raise imaplib.IMAP4.error("LOGIN failed for s3cret")
    with pytest.raises(RuntimeError) as e:
        ImapChannel(svc, {"host": "h", "user": "u"}, connect=boom, password="s3cret").poll()
    assert "s3cret" not in str(e.value) and "***" in str(e.value)


def test_missing_password_is_a_clear_error(svc, monkeypatch):
    monkeypatch.delenv("PITH_IMAP_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="no IMAP password"):
        ImapChannel(svc, {"host": "h", "user": "u"}).poll()


def test_tls_connection_verifies_the_server_certificate(svc, monkeypatch):
    import ssl
    seen = {}

    class Rec:
        def __init__(self, host, port, *, ssl_context=None, timeout=None):
            seen["ctx"], seen["timeout"] = ssl_context, timeout

        def login(self, user, pw):
            raise imaplib.IMAP4.error("stop here")

        def logout(self):
            """Part of the imaplib surface the channel closes with."""

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Rec)
    with pytest.raises(RuntimeError):
        ImapChannel(svc, {"host": "mail.example", "user": "me"}, password="pw").poll()
    assert seen["ctx"].verify_mode == ssl.CERT_REQUIRED and seen["ctx"].check_hostname and seen["timeout"]

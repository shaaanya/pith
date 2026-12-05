"""An in-process stand-in for imaplib.IMAP4_SSL: one password, two folders, an empty mailbox."""
# pylint: disable=missing-function-docstring  # the methods mirror imaplib.IMAP4_SSL
import imaplib

PW = 'app"pass\\word'


class FakeMail:
    """Stands in for imaplib.IMAP4_SSL; `create` must never be reached."""

    folders = ("Pith", '"My Saves"')
    calls: list = []

    def __init__(self, host, port, **_kw):
        self.calls.append(("open", host, port))

    def login(self, user, password):
        if password != PW:
            quoted = password.replace("\\", "\\\\").replace('"', '\\"')
            raise imaplib.IMAP4.error(f'bad LOGIN {user} "{quoted}" / {password}')

    def select(self, folder, readonly=False):
        self.calls.append(("select", folder, readonly))
        return ("OK" if folder in self.folders else "NO"), [b""]

    def response(self, code):
        return code, [b"1"]

    def uid(self, *_a):
        return "OK", [b""]

    def create(self, *_a):
        raise AssertionError("CREATE must never be sent")

    def logout(self):
        self.calls.append(("logout",))

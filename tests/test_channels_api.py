"""Dashboard channel setup routes: secrets are write-only and the request cannot weaken them."""
import json
import ssl
import stat

import pytest
from stubs.fake_imap import PW, FakeMail
from stubs.fake_telegram import FakeTelegram
from test_connect import mail_fixture  # noqa: F401  # pylint: disable=unused-import
from test_dashboard import client_fixture, srv_fixture  # noqa: F401  # pylint: disable=unused-import

from pith.adapters.base import ChannelState

MAIL = {"host": "imap.example.com", "user": "me@example.com", "password": PW}


@pytest.fixture(autouse=True)
def _no_env_secrets(monkeypatch):
    """Real secrets of the machine running the tests must not leak in."""
    monkeypatch.delenv("PITH_TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("PITH_IMAP_PASSWORD", raising=False)


@pytest.fixture(name="fake")
def fake_fixture(svc):
    """A fake Telegram, aimed at from the config file side: the API cannot set the base URL."""
    with FakeTelegram() as f:
        svc.cfg.channels = {"telegram": {"api_base": f.url}}
        (svc.cfg.home / "config.toml").write_text(
            f'[channels.telegram]\napi_base = "{f.url}"\n', "utf-8")
        yield f


def call(client, method, path, body=None, secret=PW):
    """One request; asserts the secret is in no response, whatever the status."""
    status, obj, _ = client.req(method, path, body=body)
    assert secret not in json.dumps(obj)
    return status, obj


def mode(path):
    """Permission bits of `path`."""
    return stat.S_IMODE(path.stat().st_mode)


def test_overview_reports_channels_not_running_without_pith_run(client, srv):
    """A bare dashboard says channels are not running."""
    status, out = call(client, "GET", "/api/channels")
    assert status == 200 and out["running"] is False
    assert out["channels"]["telegram"]["enabled"] is False
    assert out["channels"]["imap"]["secret"] is None
    assert out["presets"]["gmail"]["host"] == "imap.gmail.com"
    srv.runs_channels = True
    assert call(client, "GET", "/api/channels")[1]["running"] is True


def test_telegram_connect_pair_and_disconnect(client, svc, srv, fake):
    """The whole Telegram journey, applied live."""
    seen = []
    srv.listeners.append(seen.append)
    token = {"token": fake.token}
    status, out = call(client, "POST", "/api/channels/telegram/test", token, fake.token)
    assert status == 200 and out["ok"] is True and not seen
    status, out = call(client, "POST", "/api/channels/telegram", token, fake.token)
    assert status == 200 and out["bot"].startswith("@")
    assert out["channels"]["telegram"]["enabled"] is True
    assert out["channels"]["telegram"]["secret"] == "file"
    assert mode(svc.cfg.home / "telegram_token") == 0o600
    assert svc.cfg.channels["telegram"]["enabled"] is True and len(seen) == 1
    status, out = call(client, "POST", "/api/channels/telegram/pair", None, fake.token)
    assert status == 200 and out["code"] == ChannelState(svc.conn, "telegram").get("pairing_code")
    status, out = call(client, "DELETE", "/api/channels/telegram", None, fake.token)
    assert status == 200 and out["channels"]["telegram"]["enabled"] is False
    assert not (svc.cfg.home / "telegram_token").exists() and len(seen) == 2


def test_another_bots_token_forgets_the_old_bots_cursor_and_pairings(client, svc, fake):
    """State survives the same bot only."""
    call(client, "POST", "/api/channels/telegram", {"token": fake.token}, fake.token)
    ChannelState(svc.conn, "telegram").set("offset", "500")
    call(client, "POST", "/api/channels/telegram", {"token": fake.token}, fake.token)
    assert ChannelState(svc.conn, "telegram").get("offset") == "500"
    (svc.cfg.home / "telegram_token").write_text("999:OLD-BOT\n", "utf-8")
    call(client, "POST", "/api/channels/telegram", {"token": fake.token}, fake.token)
    assert ChannelState(svc.conn, "telegram").get("offset") is None


@pytest.mark.usefixtures("fake")
@pytest.mark.parametrize("body", [{"api_base": "http://evil.example"}, {"token": 5}, ["x"]])
def test_telegram_refuses_anything_but_a_token(client, svc, body):
    """The API base and odd bodies are refused."""
    status, _ = call(client, "POST", "/api/channels/telegram", body)
    assert status == 400 and not (svc.cfg.home / "telegram_token").exists()


@pytest.mark.usefixtures("fake")
def test_rejected_token_is_not_echoed(client):
    """A refused token never comes back."""
    bad = "999:WRONG-SECRET"
    assert call(client, "POST", "/api/channels/telegram", {"token": bad}, bad)[0] == 400
    out = call(client, "POST", "/api/channels/telegram/test", {"token": bad}, bad)[1]
    assert out["ok"] is False


def test_imap_test_and_connect_keep_the_password_private(client, svc, mail):
    """Password goes to a 0600 file only."""
    status, out = call(client, "POST", "/api/channels/imap/test", MAIL)
    assert status == 200 and out["ok"] is True and not (svc.cfg.home / "imap_password").exists()
    status, out = call(client, "POST", "/api/channels/imap", MAIL)
    assert status == 200 and out["channels"]["imap"]["user"] == "me@example.com"
    assert mode(svc.cfg.home / "imap_password") == 0o600
    assert PW not in (svc.cfg.home / "config.toml").read_text("utf-8")
    assert call(client, "POST", "/api/channels/imap/test", {})[1]["ok"] is True
    assert not any(c[0] == "create" for c in mail.calls)
    wrong = "wrong-password-xyz"
    assert call(client, "POST", "/api/channels/imap/test", MAIL | {"password": wrong},
                wrong)[1]["ok"] is False


@pytest.mark.parametrize("change", [{"host": "imap.evil.example"}, {"user": "other@example.com"}])
@pytest.mark.parametrize("route", ["/api/channels/imap", "/api/channels/imap/test"])
def test_host_or_user_change_needs_the_password_again(client, svc, mail, change, route):
    """A saved password cannot be redirected."""
    call(client, "POST", "/api/channels/imap", MAIL)
    mail.calls.clear()
    status, out = call(client, "POST", route, change)
    assert status == 400 and "password again" in out["error"] and not mail.calls
    assert svc.cfg.channels["imap"]["host"] == "imap.example.com"


@pytest.mark.parametrize("extra", [{"ssl": False}, {"port": 1143}, {"port": 995},
                                   {"api_base": "http://x"}])
@pytest.mark.parametrize("route", ["/api/channels/imap", "/api/channels/imap/test"])
def test_dashboard_cannot_weaken_the_mail_connection(client, svc, mail, extra, route):
    """No plain text, odd ports or extra keys."""
    assert call(client, "POST", route, MAIL | extra)[0] == 400
    assert not mail.calls and not (svc.cfg.home / "imap_password").exists()


def test_imap_port_143_is_accepted_and_certificates_are_verified(client, monkeypatch):
    """TLS stays verified."""
    contexts = []

    class Recording(FakeMail):
        """FakeMail that keeps the TLS context."""

        def __init__(self, host, port, **kw):
            contexts.append(kw["ssl_context"])
            super().__init__(host, port)

    monkeypatch.setattr("imaplib.IMAP4_SSL", Recording)
    assert call(client, "POST", "/api/channels/imap/test", MAIL | {"port": 143})[1]["ok"] is True
    assert contexts[0].verify_mode == ssl.CERT_REQUIRED and contexts[0].check_hostname


def test_environment_secret_is_reported_as_such(client, monkeypatch):
    """An env secret is named, not shown."""
    monkeypatch.setenv("PITH_IMAP_PASSWORD", PW)
    assert call(client, "GET", "/api/channels")[1]["channels"]["imap"]["secret"] == "env"


@pytest.mark.parametrize("method,path,status", [
    ("POST", "/api/channels/slack", 404), ("GET", "/api/channels/imap", 405),
    ("POST", "/api/channels/imap/pair", 404), ("POST", "/api/channels", 405)])
def test_channel_route_table(client, method, path, status):
    """Unknown channels and methods."""
    assert call(client, method, path, {} if method == "POST" else None)[0] == status

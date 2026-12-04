"""Channel setup core: the one path the wizard and the dashboard share for Telegram and email."""
# pylint: disable=missing-function-docstring
import imaplib
import stat
import tomllib

import pytest
from stubs.fake_telegram import FakeTelegram

from pith.adapters import connect
from pith.adapters.base import ChannelState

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

    def create(self, *_a):
        raise AssertionError("CREATE must never be sent")

    def logout(self):
        self.calls.append(("logout",))


@pytest.fixture(name="mail")
def mail_fixture(monkeypatch):
    monkeypatch.setattr(FakeMail, "calls", [])
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeMail)
    return FakeMail


@pytest.fixture(name="fake")
def fake_fixture():
    with FakeTelegram() as f:
        yield f


def raw_config(svc):
    return tomllib.loads((svc.cfg.home / "config.toml").read_text("utf-8"))


def use(svc, cfg):
    svc.cfg = cfg
    return svc


def connect_mail(svc, **kw):
    args = {"host": "imap.example.com", "user": "me@example.com", "password": PW, "env": {}} | kw
    env = args.pop("env")
    return connect.connect_imap(svc, args, env=env)


def check_mail(svc, **values):
    return connect.test_imap(svc, values, env={})


def test_presets_cover_the_named_providers_only():
    assert list(connect.PRESETS) == ["gmail", "icloud", "fastmail", "other"]
    for name, p in connect.PRESETS.items():
        assert p["port"] == 993 and p["folder_help"]
        assert bool(p["host"]) == bool(p["help"]) == (name != "other")


def test_imap_connect_saves_private_password_and_keeps_every_other_key(svc):
    (svc.cfg.home / "config.toml").write_text(
        "[channels.imap]\ninterval = 5\n[channels.telegram]\nenabled = true\nreminders = true\n"
        "[privacy]\nallow_remote = false\n", encoding="utf-8")
    cfg = connect_mail(svc)
    path = svc.cfg.home / "imap_password"
    assert path.read_text("utf-8") == PW + "\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    raw = raw_config(svc)
    assert raw["channels"]["imap"] == {
        "interval": 5, "enabled": True, "host": "imap.example.com", "user": "me@example.com",
        "folder": "Pith", "port": 993, "ssl": True}
    assert raw["channels"]["telegram"] == {"enabled": True, "reminders": True}
    assert raw["privacy"] == {"allow_remote": False}
    assert cfg.channels["imap"]["enabled"] is True
    assert PW not in (svc.cfg.home / "config.toml").read_text("utf-8")


def test_saved_password_is_reused_only_for_the_same_host_and_user(svc):
    use(svc, connect_mail(svc))
    use(svc, connect_mail(svc, password="", folder="Saves"))
    assert svc.cfg.channels["imap"]["folder"] == "Saves"
    for change in ({"host": "evil.example.net"}, {"user": "other@example.com"}):
        with pytest.raises(ValueError, match="password"):
            connect_mail(svc, password=None, **change)
        with pytest.raises(ValueError, match="password"):
            connect.test_imap(svc, {"host": "imap.example.com", "user": "me@example.com"}
                              | change, env={})
    assert svc.cfg.channels["imap"]["host"] == "imap.example.com"


def test_environment_password_is_not_silently_overridden_or_redirected(svc):
    env = {"PITH_IMAP_PASSWORD": PW}
    with pytest.raises(ValueError, match="PITH_IMAP_PASSWORD") as e:
        connect_mail(svc, password="something else", env=env)
    assert PW not in str(e.value)
    with pytest.raises(ValueError, match="password"):
        connect_mail(svc, password=None, env=env)
    use(svc, connect_mail(svc, env=env))
    assert not (svc.cfg.home / "imap_password").exists()
    assert connect.status(svc, "imap", env=env)["secret"] == "env"


@pytest.mark.parametrize("bad", [
    {"host": ""}, {"host": "a b"}, {"user": ""}, {"user": "me\r\nx LOGOUT"}, {"folder": ""},
    {"folder": "Pi\r\nth"}, {"folder": "Пит"}, {"password": "pässword"}, {"port": 0},
    {"port": "993"}])
def test_imap_connect_refuses_unusable_values_and_writes_nothing(svc, bad):
    with pytest.raises(ValueError):
        connect_mail(svc, **bad)
    assert not (svc.cfg.home / "config.toml").exists()
    assert not (svc.cfg.home / "imap_password").exists()


def test_imap_refuses_settings_it_does_not_know(svc):
    with pytest.raises(ValueError, match="ssl"):
        connect_mail(svc, ssl=False)


def test_changing_the_mailbox_forgets_the_old_cursor(svc):
    use(svc, connect_mail(svc))
    state = ChannelState(svc.conn, "imap")
    state.set("last_uid", "9")
    use(svc, connect_mail(svc))
    assert state.get("last_uid") == "9"
    use(svc, connect_mail(svc, folder="Other"))
    assert state.get("last_uid") is None


def test_first_save_over_a_hand_written_section_without_folder_keeps_the_cursor(svc):
    (svc.cfg.home / "config.toml").write_text(
        '[channels.imap]\nhost = "imap.example.com"\nuser = "me@example.com"\n',
        encoding="utf-8")
    use(svc, connect.settings.write_channel(svc.cfg, "imap", {"enabled": True}))
    state = ChannelState(svc.conn, "imap")
    state.set("last_uid", "9")
    connect_mail(svc)
    assert state.get("last_uid") == "9"


def test_imap_test_logs_in_and_opens_the_folder_read_only(svc, mail):
    res = check_mail(svc, host="imap.example.com", user="me",
                     password=PW, folder="My Saves")
    assert res["ok"] is True
    assert ("select", '"My Saves"', True) in mail.calls and mail.calls[-1] == ("logout",)
    assert not (svc.cfg.home / "imap_password").exists()


def test_imap_test_missing_folder_explains_how_to_create_it(svc, mail):
    res = check_mail(svc, host="imap.gmail.com", user="me",
                     password=PW)
    assert res["ok"] is True
    res = check_mail(svc, host="imap.gmail.com", user="me",
                     password=PW, folder="Nope")
    assert res["ok"] is False
    assert "Nope" in res["message"] and connect.PRESETS["gmail"]["folder_help"] in res["message"]
    assert mail.calls[-1] == ("logout",)


def test_imap_test_error_never_contains_the_password(svc, mail):
    wrong = 'hun"ter\\2'
    res = check_mail(svc, host="imap.example.com", user="me",
                     password=wrong)
    assert res["ok"] is False and "***" in res["message"]
    assert wrong not in res["message"] and 'hun\\"ter\\\\2' not in res["message"]
    assert mail.calls[-1] == ("logout",)


def test_imap_test_without_arguments_uses_the_saved_channel(svc, mail):
    use(svc, connect_mail(svc))
    assert connect.test_imap(svc, env={})["ok"] is True
    assert ("open", "imap.example.com", 993) in mail.calls


def test_telegram_connect_verifies_saves_and_enables(svc, fake):
    cfg, bot = connect.connect_telegram(svc, fake.token, api_base=fake.url, env={})
    assert bot
    path = svc.cfg.home / "telegram_token"
    assert path.read_text("utf-8").strip() == fake.token
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert cfg.channels["telegram"]["enabled"] is True
    use(svc, cfg)
    assert connect.connect_telegram(svc, None, api_base=fake.url, env={})[1] == bot
    assert connect.test_telegram(svc, api_base=fake.url, env={})["ok"] is True


def test_telegram_rejected_token_writes_nothing(svc, fake):
    with pytest.raises(connect.Rejected) as e:
        connect.connect_telegram(svc, "999:WRONG-SECRET", api_base=fake.url, env={})
    assert "WRONG-SECRET" not in str(e.value)
    assert not (svc.cfg.home / "telegram_token").exists()
    assert not (svc.cfg.home / "config.toml").exists()
    res = connect.test_telegram(svc, "999:WRONG-SECRET", api_base=fake.url, env={})
    assert res["ok"] is False and "WRONG-SECRET" not in res["message"]


def test_telegram_errors_never_contain_the_token(svc):
    res = connect.test_telegram(svc, "123:TOPSECRET", api_base="nonsense", env={})
    assert res["ok"] is False and "TOPSECRET" not in res["message"]


def test_telegram_saved_token_that_is_rejected_still_enables_unchecked(svc, fake):
    (svc.cfg.home / "telegram_token").write_text("111:old-token\n", encoding="utf-8")
    cfg, bot = connect.connect_telegram(svc, api_base=fake.url, env={})
    assert bot is None and cfg.channels["telegram"]["enabled"] is True


def test_telegram_unreachable_is_saved_unchecked(svc):
    cfg, bot = connect.connect_telegram(svc, "123:abc", api_base="http://127.0.0.1:9", env={})
    assert bot is None and cfg.channels["telegram"]["enabled"] is True


def test_telegram_environment_token_cannot_be_overridden(svc, fake):
    env = {"PITH_TELEGRAM_TOKEN": "111:from-env"}
    with pytest.raises(ValueError, match="PITH_TELEGRAM_TOKEN"):
        connect.connect_telegram(svc, fake.token, api_base=fake.url, env=env)
    assert not (svc.cfg.home / "telegram_token").exists()


def test_status_reports_without_secrets(svc, fake):
    assert connect.status(svc, "telegram", env={}) == {
        "channel": "telegram", "enabled": False, "secret": None, "last_ok_at": None,
        "last_error": None, "submitted": 0, "paired": 0, "pairing_pending": False}
    use(svc, connect.connect_telegram(svc, fake.token, api_base=fake.url, env={})[0])
    code = connect.pairing_code(svc)
    got = connect.status(svc, "telegram", env={})
    assert got["secret"] == "file" and got["enabled"] and got["pairing_pending"]
    assert code not in str(got) and fake.token not in str(got)
    use(svc, connect_mail(svc))
    mail = connect.status(svc, "imap", env={})
    assert mail["host"] == "imap.example.com" and mail["folder"] == "Pith" and PW not in str(mail)
    with pytest.raises(ValueError, match="unknown channel"):
        connect.status(svc, "fs")


@pytest.mark.parametrize("name", ["telegram", "imap"])
def test_disconnect_disables_removes_the_secret_and_forgets_state(svc, fake, name):
    if name == "telegram":
        use(svc, connect.connect_telegram(svc, fake.token, api_base=fake.url, env={})[0])
    else:
        use(svc, connect_mail(svc))
    ChannelState(svc.conn, name).set("paired", "[5]")
    use(svc, connect.disconnect(svc, name))
    assert svc.cfg.channels[name]["enabled"] is False
    assert connect.status(svc, name, env={})["secret"] is None
    assert ChannelState(svc.conn, name).get("paired") is None

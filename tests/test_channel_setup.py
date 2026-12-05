"""`pith setup`: the interactive channel setup for Telegram and email."""
# pylint: disable=missing-function-docstring
import imaplib
import os
import stat
import subprocess
import sys

import pytest
from stubs.fake_imap import PW, FakeMail
from stubs.fake_telegram import FakeTelegram

from pith.adapters import connect
from pith.adapters.setup import run_setup
from pith.config import load_config


@pytest.fixture(name="fake")
def fake_fixture():
    with FakeTelegram() as f:
        yield f


class Script:
    """Scripted answers; collects what the flow prints."""

    def __init__(self, answers, secrets):
        self.answers, self.secrets, self.lines = list(answers), list(secrets), []

    def input(self, _prompt=""):
        return self.answers.pop(0)

    def secret(self, _prompt=""):
        return self.secrets.pop(0)

    def out(self, text=""):
        self.lines.append(str(text))

    @property
    def text(self):
        return "\n".join(self.lines)


def go(svc, fake, answers, secrets, api_base=None):
    sc = Script(answers, secrets)
    rc = run_setup(svc, input_fn=sc.input, secret_fn=sc.secret, out=sc.out,
                   api_base=api_base or fake.url)
    return rc, sc


def enabled(svc):
    if not (svc.cfg.home / "config.toml").exists():
        return False
    cfg = load_config(svc.cfg.home / "config.toml", {"PITH_HOME": str(svc.cfg.home)})
    return cfg.channels.get("telegram", {}).get("enabled") is True


def code_of(svc):
    r = svc.conn.execute("SELECT value FROM channel_state WHERE channel='telegram'"
                         " AND key='pairing_code'").fetchone()
    return r[0] if r else None


def test_happy_path_saves_token_enables_channel_and_prints_code(svc, fake):
    rc, sc = go(svc, fake, ["1"], [fake.token])
    assert rc == 0
    tok = svc.cfg.home / "telegram_token"
    assert tok.read_text().strip() == fake.token
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600
    assert enabled(svc)
    code = code_of(svc)
    assert code and code in sc.text and "@pith_test_bot" in sc.text and "pith run" in sc.text
    assert "restart" in sc.text  # a running Pith does not see a save made here
    assert fake.token not in sc.text  # the token is never echoed


def test_bad_token_then_good_token(svc, fake):
    rc, sc = go(svc, fake, ["1"], ["999:wrong", fake.token])
    assert rc == 0 and "rejected" in sc.text
    assert (svc.cfg.home / "telegram_token").read_text().strip() == fake.token


def test_three_bad_tokens_give_up_and_write_nothing(svc, fake):
    rc, _ = go(svc, fake, ["1"], ["1:a", "2:b", "3:c"])
    assert rc == 1
    assert not (svc.cfg.home / "telegram_token").exists() and not enabled(svc)


def test_unreachable_telegram_saves_anyway(svc, fake):
    rc, sc = go(svc, fake, ["1"], ["123:offline-token"], api_base="http://127.0.0.1:9")
    assert rc == 0 and "could not reach" in sc.text.lower()
    assert (svc.cfg.home / "telegram_token").read_text().strip() == "123:offline-token"
    assert enabled(svc)


def test_skip_writes_nothing(svc, fake):
    rc, _ = go(svc, fake, ["0"], [])
    assert rc == 0 and not (svc.cfg.home / "telegram_token").exists() and not enabled(svc)


def test_existing_config_is_kept_and_backed_up(svc, fake):
    cfgfile = svc.cfg.home / "config.toml"
    cfgfile.write_text("[http]\nport = 9999\n")
    rc, _ = go(svc, fake, ["1"], [fake.token])
    assert rc == 0
    new = load_config(cfgfile, {"PITH_HOME": str(svc.cfg.home)})
    assert new.http_port == 9999 and new.channels["telegram"]["enabled"] is True
    assert cfgfile.with_name("config.toml.bak").read_text() == "[http]\nport = 9999\n"


def test_existing_token_can_be_kept(svc, fake):
    (svc.cfg.home / "telegram_token").write_text("111:old-token\n")
    rc, sc = go(svc, fake, ["1", "n"], [])  # "n": do not replace; no token prompt happens
    assert rc == 0
    assert (svc.cfg.home / "telegram_token").read_text().strip() == "111:old-token"
    assert enabled(svc) and code_of(svc) in sc.text


def test_cli_setup_skip_and_plain_init_still_non_interactive(tmp_path):
    home = tmp_path / "h"
    env = {**os.environ, "PITH_HOME": str(home), "HOME": str(home) + "-userhome"}

    def run(*args, stdin=""):
        return subprocess.run([sys.executable, "-m", "pith.cli", *args], env=env, input=stdin,
                              capture_output=True, text=True, timeout=60, check=False)
    r = run("init")  # no terminal: no prompts, same output as before
    assert r.returncode == 0 and "initialized" in r.stdout and "Select" not in r.stdout
    r = run("setup", stdin="0\n")
    assert r.returncode == 0 and "Select" in r.stdout


@pytest.fixture(name="mail")
def mail_fixture(monkeypatch):
    monkeypatch.delenv("PITH_IMAP_PASSWORD", raising=False)
    monkeypatch.setattr(FakeMail, "calls", [])
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeMail)
    return FakeMail


def email(svc, answers, secrets):
    sc = Script(answers, secrets)
    rc = run_setup(svc, input_fn=sc.input, secret_fn=sc.secret, out=sc.out)
    assert not sc.answers and not sc.secrets, sc.text  # every scripted answer was asked for
    return rc, sc


def saved(svc):
    path = svc.cfg.home / "config.toml"
    if not path.exists():
        return None
    return load_config(path, {"PITH_HOME": str(svc.cfg.home)}).channels.get("imap")


def nothing_saved(svc):
    return saved(svc) is None and not (svc.cfg.home / "imap_password").exists()


def test_email_preset_is_tested_then_saved_with_a_private_password(svc, mail):
    rc, sc = email(svc, ["2", "1", "me@gmail.com", ""], [PW])  # Gmail, default folder
    assert rc == 0, sc.text
    secret = svc.cfg.home / "imap_password"
    assert secret.read_text().rstrip("\n") == PW and stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert saved(svc) == {"enabled": True, "host": "imap.gmail.com", "user": "me@gmail.com",
                          "folder": "Pith", "port": 993, "ssl": True}
    assert ("select", "Pith", True) in mail.calls
    gmail = connect.PRESETS["gmail"]
    assert gmail["help"] in sc.text and gmail["password_help"] in sc.text
    assert "pith run" in sc.text and "restart" in sc.text and PW not in sc.text


def test_email_wrong_password_is_scrubbed_and_gives_up_writing_nothing(svc, mail):
    wrong = 'nope"secret\\word'
    rc, sc = email(svc, ["email", "other", "mail.example.com", "me", ""] + ["", "", ""] * 2,
                   [wrong] * 3)
    assert rc == 1 and "Nothing was changed" in sc.text and nothing_saved(svc)
    assert "secret" not in sc.text.replace("PITH_", "")
    assert ("open", "mail.example.com", 993) in mail.calls


def test_email_missing_folder_says_how_to_create_it_and_can_be_retried(svc, mail):
    rc, sc = email(svc, ["2", "3", "me@fastmail.com", "Nope", "", "Pith"], [PW, PW])
    assert rc == 0 and connect.PRESETS["fastmail"]["folder_help"] in sc.text
    assert saved(svc)["folder"] == "Pith" and mail.calls  # FakeMail.create would have raised


def test_email_saved_password_is_kept_on_enter(svc, mail):
    email(svc, ["2", "1", "me@gmail.com", ""], [PW])
    svc.cfg = load_config(svc.cfg.home / "config.toml", {"PITH_HOME": str(svc.cfg.home)})
    rc, sc = email(svc, ["2", "", "", "My Saves"], [""])  # Enter keeps provider and address
    assert rc == 0, sc.text
    assert saved(svc)["folder"] == "My Saves" and saved(svc)["user"] == "me@gmail.com"
    assert (svc.cfg.home / "imap_password").read_text().rstrip("\n") == PW
    assert mail.calls


def test_email_environment_password_is_never_written(svc, mail, monkeypatch):
    monkeypatch.setenv("PITH_IMAP_PASSWORD", PW)
    rc, sc = email(svc, ["2", "1", "me@gmail.com", ""], [PW])  # a new address: retyped once
    assert rc == 0, sc.text
    assert saved(svc)["enabled"] and not (svc.cfg.home / "imap_password").exists()
    svc.cfg = load_config(svc.cfg.home / "config.toml", {"PITH_HOME": str(svc.cfg.home)})
    rc, sc = email(svc, ["2", "", "", ""], [])  # same server and address: no prompt
    assert rc == 0 and "PITH_IMAP_PASSWORD" in sc.text and PW not in sc.text and mail.calls


@pytest.mark.parametrize("answers, rc", [(["2", "0"], 0), (["2", "9"], 1)])
def test_email_skipped_or_unknown_provider_writes_nothing(svc, mail, answers, rc):
    assert email(svc, answers, [])[0] == rc
    assert nothing_saved(svc) and not mail.calls

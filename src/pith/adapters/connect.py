"""Setting up the Telegram and email channels: the one path `pith setup` and the dashboard share.

Secrets go to private files in the Pith home (or come from the environment) and never into
config.toml, a return value or an error. Functions that change the config return it as saved."""
from __future__ import annotations

import imaplib
import json
import os
from collections.abc import Mapping
from pathlib import Path

from pith import settings
from pith.adapters import imap, telegram_bot
from pith.adapters.base import ChannelState, write_secret
from pith.config import Config

# channel -> (environment variable, file in the Pith home) that can hold its secret
_SECRETS = {"telegram": ("PITH_TELEGRAM_TOKEN", "telegram_token"),
            "imap": ("PITH_IMAP_PASSWORD", "imap_password")}

MAIL_KEYS = ("host", "user", "password", "folder", "port")

PRESETS = {
    "gmail": {
        "label": "Gmail", "host": "imap.gmail.com", "port": 993,
        "help": "https://support.google.com/accounts/answer/185833",
        "password_help": "Gmail app passwords need 2-Step Verification and may be unavailable on "
                         "work or school accounts or with Advanced Protection.",
        "folder_help": "In Gmail on the web, create a label with this name and keep it shown in "
                       "IMAP (Settings, Labels)."},
    "icloud": {
        "label": "iCloud Mail", "host": "imap.mail.me.com", "port": 993,
        "help": "https://support.apple.com/en-us/102654",
        "password_help": "The iCloud IMAP username is usually the part of your address before @; "
                         "try the full address if that fails.",
        "folder_help": "In Mail on iCloud.com or on your device, add a mailbox with this name."},
    "fastmail": {
        "label": "Fastmail", "host": "imap.fastmail.com", "port": 993,
        "help": "https://www.fastmail.help/hc/en-us/articles/360058752854",
        "password_help": "Fastmail Basic plans have no IMAP and no app passwords.",
        "folder_help": "In Fastmail on the web, create a folder with this name."},
    "other": {
        "label": "Other", "host": "", "port": 993, "help": "", "password_help": "",
        "folder_help": "In your mail app, create a folder with this name."},
}


class Rejected(ValueError):
    """The token cannot be used: malformed, or refused by Telegram."""


def _known(name: str) -> None:
    if name not in _SECRETS:
        raise ValueError(f"unknown channel {name!r} (known: {', '.join(_SECRETS)})")


def _secret_source(cfg: Config, name: str, env: Mapping) -> str | None:
    var, filename = _SECRETS[name]
    if (env.get(var) or "").strip():
        return "env"
    try:
        return "file" if (Path(cfg.home) / filename).read_text("utf-8").strip() else None
    except OSError:
        return None


def _not_shadowed(name: str, secret: str, env: Mapping) -> None:
    var = _SECRETS[name][0]
    if (env.get(var) or "").strip() not in ("", secret):
        raise ValueError(f"{var} is set and overrides anything saved here; change or unset it")


def _save_secret(cfg: Config, name: str, secret: str, env: Mapping) -> None:
    var, filename = _SECRETS[name]
    if (env.get(var) or "").strip():
        return  # the environment already provides exactly this value
    try:
        write_secret(cfg.home, filename, secret)
    except OSError as e:
        raise ValueError(f"cannot save {filename}: {e}") from e


def status(svc, name: str, *, env: Mapping = os.environ) -> dict:
    """What is configured and what the channel last reported; no network and no secrets."""
    _known(name)
    section, state = svc.cfg.channels.get(name, {}), ChannelState(svc.conn, name)
    out = {"channel": name, "enabled": section.get("enabled") is True,
           "secret": _secret_source(svc.cfg, name, env),
           "last_ok_at": state.get("last_ok_at"), "last_error": state.get("last_error") or None,
           "submitted": int(state.get("submitted", "0"))}
    if name == "telegram":
        return out | {"paired": len(json.loads(state.get("paired") or "[]")),
                      "pairing_pending": bool(state.get("pairing_code"))}
    return out | {k: section.get(k) for k in ("host", "user", "folder", "port")}


def _check_telegram(svc, token: str | None, api_base: str | None,
                    env: Mapping) -> tuple[str, str | None]:
    """(token, bot name or None when Telegram is unreachable); `token` None means the saved one."""
    if token is None:
        token = telegram_bot.load_token(svc.cfg, env)
    else:
        token = token.strip()
        _not_shadowed("telegram", token, env)
    section = svc.cfg.channels.get("telegram", {})
    base = api_base or str(section.get("api_base", telegram_bot.DEFAULT_API))
    try:
        return token, telegram_bot.check_token(token, base)
    except ValueError as e:
        text = str(e).replace(token, "***") if token else str(e)
        raise Rejected(text) from None
    except RuntimeError:
        return token, None


def test_telegram(svc, token: str | None = None, *, api_base: str | None = None,
                  env: Mapping = os.environ) -> dict:
    """{"ok", "message"} for a token (default: the saved one); writes nothing."""
    try:
        _, bot = _check_telegram(svc, token, api_base, env)
    except Rejected as e:
        return {"ok": False, "message": str(e)}
    if bot is None:
        return {"ok": False, "message": "Could not reach Telegram to check the token."}
    return {"ok": True, "message": f"Telegram accepts the token for {bot}."}


def connect_telegram(svc, token: str | None = None, *, api_base: str | None = None,
                     env: Mapping = os.environ) -> tuple[Config, str | None]:
    """Check the token, save it and enable the channel; returns (config, bot name). An
    unreachable Telegram saves unchecked (name None). A rejected new token raises Rejected and
    writes nothing; a saved one (`token` None) that is rejected enables the channel unchecked.
    A token of another bot forgets the pairings and update offset of the old one."""
    try:
        old = telegram_bot.load_token(svc.cfg, env)
    except ValueError:
        old = None
    try:
        value, bot = _check_telegram(svc, token, api_base, env)
    except Rejected:
        if token is not None:
            raise
        value, bot = "", None
    if token is not None:
        _save_secret(svc.cfg, "telegram", value, env)
        # update offsets and paired chats belong to one bot (the number before the colon)
        if old and old.split(":")[0] != value.split(":")[0]:
            ChannelState(svc.conn, "telegram").reset()
    return settings.write_channel(svc.cfg, "telegram", {"enabled": True}), bot


def pairing_code(svc) -> str:
    """A fresh one-time code to send to the bot."""
    return telegram_bot.new_pairing_code(ChannelState(svc.conn, "telegram"))


def _plain(label: str, value, spaces: bool = False) -> str:
    """A non-empty printable ASCII value: anything else cannot go into an IMAP command."""
    if not (isinstance(value, str) and value and value.isascii() and value.isprintable()
            and (spaces or " " not in value)):
        raise ValueError(f"{label} must be plain ASCII text{'' if spaces else ' without spaces'}")
    return value


def _mail_settings(svc, values: Mapping, env: Mapping) -> tuple[dict, str, str | None]:
    """(section, password to use, password as given) for `values`, which may hold MAIL_KEYS; a
    missing or None value comes from the saved channel. The saved password is only reused for the
    saved host and user, so it cannot be sent elsewhere."""
    if extra := sorted(set(values) - set(MAIL_KEYS)):
        raise ValueError(f"not a mail setting: {', '.join(extra)}")
    old = svc.cfg.channels.get("imap", {})
    new = {k: v.strip() if isinstance(v, str) and k != "password" else v
           for k, v in values.items() if v is not None}
    password = new.get("password")
    host = _plain("the mail server", new.get("host", old.get("host")))
    user = _plain("the address", new.get("user", old.get("user")))
    folder = _plain("the folder", new.get("folder", old.get("folder", "Pith")), spaces=True)
    same_host = host == old.get("host")
    port = new.get("port", old.get("port", 993) if same_host else 993)
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise ValueError("the port must be a number from 1 to 65535")
    if password:
        _not_shadowed("imap", password, env)
    elif not (same_host and user == old.get("user")):
        raise ValueError("enter the password again to use a new mail server or address")
    secret = _plain("the password", password or imap.load_password(svc.cfg, env), spaces=True)
    section = {"host": host, "user": user, "folder": folder, "port": port, "ssl": True}
    return section, secret, password


def test_imap(svc, values: Mapping | None = None, *, env: Mapping = os.environ) -> dict:
    """{"ok", "message"} after logging in and opening the folder read-only; writes nothing and
    creates nothing on the server."""
    section, secret, _ = _mail_settings(svc, values or {}, env)
    name = section["folder"]
    try:
        conn = imap.ImapChannel(svc, section).open_connection(secret)
        try:
            found = conn.select(imap.mailbox(name), readonly=True)[0] == "OK"
        finally:
            imap.close(conn)
    except (imaplib.IMAP4.error, OSError) as e:
        return {"ok": False, "message": "Could not sign in to the mail server. Check the address "
                                        f"and app password. ({imap.scrub(e, secret)})"}
    if found:
        return {"ok": True, "message": f"Signed in and opened the folder {name!r}."}
    preset = next((p for p in PRESETS.values() if p["host"] == section["host"]), PRESETS["other"])
    return {"ok": False, "message": f"Signed in, but there is no folder {name!r} yet. "
                                    f"{preset['folder_help']} Then test again."}


def connect_imap(svc, values: Mapping | None = None, *, env: Mapping = os.environ) -> Config:
    """Save the mail settings and password and enable the channel (TLS only). Does not contact
    the server: use test_imap for that."""
    section, secret, typed = _mail_settings(svc, values or {}, env)
    old = svc.cfg.channels.get("imap", {})
    # the secret goes first: a failed config write must not leave the old one aimed at a new host
    if typed:
        _save_secret(svc.cfg, "imap", secret, env)
    cfg = settings.write_channel(svc.cfg, "imap", {"enabled": True, **section})
    before = (old.get("host"), old.get("user"), old.get("folder", "Pith"))
    if before != (section["host"], section["user"], section["folder"]):
        # message numbers of another mailbox or folder mean nothing here
        ChannelState(svc.conn, "imap").reset()
    return cfg


def disconnect(svc, name: str) -> Config:
    """Disable the channel, delete its saved secret and forget its pairings and cursors. A secret
    set in the environment is not ours to remove; status() keeps reporting it."""
    _known(name)
    try:
        (Path(svc.cfg.home) / _SECRETS[name][1]).unlink(missing_ok=True)
    except OSError as e:
        raise ValueError(f"cannot delete the saved secret: {e}") from e
    cfg = settings.write_channel(svc.cfg, name, {"enabled": False})
    ChannelState(svc.conn, name).reset()
    return cfg

"""Dashboard routes for setting up the Telegram and email channels, on top of adapters.connect.

Secrets are accepted in a JSON body and never returned. The request cannot weaken the connection:
no `ssl`, no Telegram API base, and no mail port other than 993 or 143. Handlers take the same
(handler, services, match, query) arguments as the rest of the route table in server.py."""
from __future__ import annotations

from pith.adapters import connect, telegram_bot
from pith.adapters.base import ChannelState

NAMES = ("telegram", "imap")
_PORTS = (993, 143)


def _fields(h) -> dict:
    body = h.json_body()
    if not isinstance(body, dict):
        raise ValueError("expected a JSON object")
    return body


def _token(h) -> str | None:
    """The token in the body; None means the saved one."""
    body = _fields(h)
    token = body.get("token")
    if set(body) - {"token"} or not isinstance(token, (str, type(None))):
        raise ValueError("only a token (text) can be set here")
    return token


def _mail(h) -> dict:
    """Mail settings from the body; connect refuses keys outside connect.MAIL_KEYS."""
    body = _fields(h)
    if body.get("port") is not None and body["port"] not in _PORTS:
        raise ValueError("the dashboard allows mail port 993 or 143; edit config.toml for others")
    return body


def overview(h, svc, _x=None, _q=None) -> dict:
    """Both channels, the mail presets, and whether this process runs channels at all."""
    return {"running": h.server.runs_channels, "presets": connect.PRESETS,
            "channels": {name: connect.status(svc, name) for name in NAMES}}


def _applied(h, svc, cfg) -> dict:
    h.server.apply_config(cfg)
    return overview(h, svc)


def _saved_token(svc) -> str | None:
    try:
        return telegram_bot.load_token(svc.cfg)
    except ValueError:
        return None


def _connect_telegram(h, svc) -> dict:
    token, old = _token(h), _saved_token(svc)
    cfg, bot = connect.connect_telegram(svc, token)
    new = _saved_token(svc)
    # update offsets and paired chats belong to one bot (the number before the colon)
    if old and new and old.split(":")[0] != new.split(":")[0]:
        ChannelState(svc.conn, "telegram").reset()
    return _applied(h, svc, cfg) | {"bot": bot}


def connect_channel(h, svc, x, _q) -> dict:
    """Save the settings of channel x[1] and enable it."""
    if x[1] == "telegram":
        return _connect_telegram(h, svc)
    return _applied(h, svc, connect.connect_imap(svc, _mail(h)))


def check_channel(h, svc, x, _q) -> dict:
    """{"ok", "message"} for the settings in the body; saves nothing."""
    if x[1] == "telegram":
        return connect.test_telegram(svc, _token(h))
    return connect.test_imap(svc, _mail(h))


def disconnect(h, svc, x, _q) -> dict:
    """Disable channel x[1] and delete its saved secret."""
    return _applied(h, svc, connect.disconnect(svc, x[1]))


def pair(h, svc, _x, _q) -> dict:
    """A fresh one-time code to send to the Telegram bot."""
    h.json_body()  # drain the request body so the connection stays in sync
    return {"code": connect.pairing_code(svc)}

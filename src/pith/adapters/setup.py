"""`pith setup` (and the tail of `pith init` in a terminal): set up a capture channel step by step.

Telegram: ask for the bot token (hidden), check it, enable the channel and print a one-time pairing
code to send to the bot. Email: pick a provider, ask for the address, folder and app password
(hidden), test the connection and save only if it works. Both save through adapters.connect. All
prompts go through injected functions so the flow is testable; no token or password is printed.
"""
from __future__ import annotations

import getpass
import sys

from pith.adapters import connect
from pith.adapters.telegram_bot import DEFAULT_API, load_token

MAX_TRIES = 3
RESTART = "If Pith is already running, restart it (`pith stop`, then `pith run`)."


def _secret(prompt: str = "") -> str:
    """Hidden input in a terminal; plain input when stdin is piped."""
    return getpass.getpass(prompt) if sys.stdin.isatty() else input(prompt)


def run_setup(svc, *, input_fn=input, secret_fn=_secret, out=print,
              api_base: str = DEFAULT_API) -> int:
    """Interactive channel setup; returns a process exit code (0 done or skipped, 1 failed)."""
    out("Select the channel you want to set up:")
    out("  1) Telegram bot  (send links, notes and files to Pith from your phone)")
    out("  2) Email  (save messages you move into one folder of your mailbox)")
    out("  0) Skip")
    choice = input_fn("> ").strip().lower()
    if choice in ("", "0", "q", "skip"):
        out("Skipped. Run `pith setup` any time to set up a channel.")
        return 0
    if choice in ("1", "telegram"):
        return _telegram(svc, input_fn, secret_fn, out, api_base)
    if choice in ("2", "email"):
        return _email(svc, input_fn, secret_fn, out)
    out(f"Unknown choice {choice!r}; nothing changed.")
    return 1


def _new_token(svc, secret_fn, out, api_base: str) -> str | None:
    """Connect with a pasted token; the bot's name, or None after too many bad tries."""
    for _ in range(MAX_TRIES):
        token = secret_fn("Paste the bot token from @BotFather (input is hidden): ").strip()
        try:
            _, name = connect.connect_telegram(svc, token, api_base=api_base)
        except connect.Rejected as e:
            out(f"That token was rejected: {e}. Try again.")
            continue
        if name is None:
            out("Could not reach Telegram to check the token, so it is saved unchecked.")
        if connect.status(svc, "telegram")["secret"] == "file":
            out(f"Saved the token to {svc.cfg.home / 'telegram_token'} (readable only by you).")
        return name or "your bot"
    out(f"Giving up after {MAX_TRIES} attempts. Nothing was changed.")
    return None


def _telegram(svc, input_fn, secret_fn, out, api_base: str) -> int:
    try:
        existing = load_token(svc.cfg, env={})
    except ValueError:
        existing = None
    keep = bool(existing) and input_fn(
        "A bot token is already saved. Replace it? [y/N] ").strip().lower() != "y"
    try:
        if keep:
            bot = connect.connect_telegram(svc, api_base=api_base, env={})[1] or "your bot"
        else:
            bot = _new_token(svc, secret_fn, out, api_base)
            if bot is None:
                return 1
    except ValueError as e:
        out(f"error: {e}")
        return 1
    out("Telegram channel enabled in the config file.")
    code = connect.pairing_code(svc)
    out("")
    out("Start Pith with:  pith run")
    out(RESTART)
    out(f"Then open a private chat with {bot} on your phone, press Start, and when the bot asks,")
    out("send it this one-time code:")
    out(f"    {code}")
    out("The bot confirms; after that, share links, notes and files to it from anywhere.")
    out("You're all set!")
    return 0


def _provider(saved_host: str | None, input_fn, out) -> tuple[str | None, int]:
    """(preset name, 0), or (None, exit code) when skipped or unknown. Enter keeps the saved one."""
    names = list(connect.PRESETS)
    current = next((n for n in names if connect.PRESETS[n]["host"] == saved_host),
                   "other" if saved_host else None)
    out("Select your mail provider:")
    for i, name in enumerate(names, 1):
        out(f"  {i}) {connect.PRESETS[name]['label']}")
    out("  0) Skip")
    default = f"[{connect.PRESETS[current]['label']}] " if current else ""
    choice = input_fn(f"{default}> ").strip().lower() or current or "0"
    if choice in ("0", "q", "skip"):
        out("Skipped. Nothing was changed.")
        return None, 0
    by_number = {str(i): n for i, n in enumerate(names, 1)}
    name = by_number.get(choice, choice)
    if name not in connect.PRESETS:
        out(f"Unknown choice {choice!r}; nothing changed.")
        return None, 1
    return name, 0


def _ask(input_fn, label: str, default: str) -> str:
    """One line of input; Enter keeps `default`."""
    hint = f" [{default}]" if default else ""
    return input_fn(f"{label}{hint}: ").strip() or default


def _password(saved: dict, values: dict, secret_fn, out) -> str | None:
    """The typed app password; None keeps the saved one (same server and address only)."""
    reusable = saved["secret"] is not None and all(
        values[k] == saved[k] for k in ("host", "user"))
    if saved["secret"] == "env":
        if reusable:
            out("The app password comes from PITH_IMAP_PASSWORD.")
            return None
        out("PITH_IMAP_PASSWORD is set: type that same password to use it with this server "
            "and address.")
    keep = " (Enter keeps the saved one)" if reusable else ""
    return secret_fn(f"App password, not your usual one{keep} (input is hidden): ") or None


def _email(svc, input_fn, secret_fn, out) -> int:
    saved = connect.status(svc, "imap")
    name, rc = _provider(saved["host"], input_fn, out)
    if name is None:
        return rc
    preset = connect.PRESETS[name]
    if preset["help"]:
        out(f"How to make an app password: {preset['help']}")
        out(preset["password_help"])
    out(preset["folder_help"])
    values = {"host": preset["host"] or saved["host"] or "", "user": saved["user"] or "",
              "folder": saved["folder"] or "Pith"}
    for _ in range(MAX_TRIES):
        if not preset["host"]:
            values["host"] = _ask(input_fn, "Mail server (IMAP, TLS)", values["host"])
        values["user"] = _ask(input_fn, "Email address (IMAP username)", values["user"])
        values["folder"] = _ask(input_fn, "Folder to read", values["folder"])
        attempt = values | {"password": _password(saved, values, secret_fn, out)}
        try:
            result = connect.test_imap(svc, attempt)
            out(result["message"])
            if result["ok"]:
                connect.connect_imap(svc, attempt)
                break
        except ValueError as e:
            out(f"error: {e}")
    else:
        out(f"Giving up after {MAX_TRIES} attempts. Nothing was changed.")
        return 1
    out("Email channel enabled in the config file.")
    out("")
    out("Start Pith with:  pith run")
    out(RESTART)
    out("Then move or label a message into that folder to save it. Pith changes nothing in your "
        "mailbox.")
    return 0

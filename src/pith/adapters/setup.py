"""`pith setup` (and the tail of `pith init` in a terminal): set up a capture channel step by step.

Telegram: ask for the bot token (hidden), check it with Telegram, save it to <home>/telegram_token
(mode 0600), enable `[channels.telegram]` in the config file, and print a one-time pairing code to
send to the bot. All prompts go through injected functions so the flow is testable; it prints the
bot's @username but never the token.
"""
from __future__ import annotations

import getpass
import sys

from pith.adapters import connect
from pith.adapters.telegram_bot import DEFAULT_API, load_token

MAX_TRIES = 3


def _secret(prompt: str = "") -> str:
    """Hidden input in a terminal; plain input when stdin is piped."""
    return getpass.getpass(prompt) if sys.stdin.isatty() else input(prompt)


def run_setup(svc, *, input_fn=input, secret_fn=_secret, out=print,
              api_base: str = DEFAULT_API) -> int:
    """Interactive channel setup; returns a process exit code (0 done or skipped, 1 failed)."""
    out("Select the channel you want to set up:")
    out("  1) Telegram bot  (send links, notes and files to Pith from your phone)")
    out("  0) Skip")
    choice = input_fn("> ").strip().lower()
    if choice in ("", "0", "q", "skip"):
        out("Skipped. Run `pith setup` any time to set up a channel.")
        return 0
    if choice not in ("1", "telegram"):
        out(f"Unknown choice {choice!r}; nothing changed.")
        return 1
    return _telegram(svc, input_fn, secret_fn, out, api_base)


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
    out(f"Then open a private chat with {bot} on your phone, press Start, and when the bot asks,")
    out("send it this one-time code:")
    out(f"    {code}")
    out("The bot confirms; after that, share links, notes and files to it from anywhere.")
    out("You're all set!")
    return 0

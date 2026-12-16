"""What the dashboard may show: local defaults, overridden by the config's [capabilities] table.

Presentation only: a hidden feature is not a permission check. Unknown keys and values of the
wrong type are ignored, so a bad override never hides the whole app.
"""
from __future__ import annotations

from pith.config import Config

FEATURES = ("channels", "models", "tasks", "privacy", "data", "media")


def _flags(raw) -> dict[str, bool]:
    """Every feature on, then each boolean override for a known feature."""
    raw = raw if isinstance(raw, dict) else {}
    return {k: raw[k] if isinstance(raw.get(k), bool) else True for k in FEATURES}


def _ai(raw) -> dict:
    """AI banner state: `paused`, an optional calm `message`, optional `quota` {used, limit}."""
    raw = raw if isinstance(raw, dict) else {}
    quota = raw.get("quota")
    ints = isinstance(quota, dict) and all(
        isinstance(quota.get(k), int) and not isinstance(quota[k], bool) and quota[k] >= 0
        for k in ("used", "limit"))
    msg = raw.get("message")
    return {"paused": raw.get("paused") is True,
            "message": msg[:300] if isinstance(msg, str) and msg.strip() else None,
            "quota": {"used": quota["used"], "limit": quota["limit"]} if ints else None}


def view(cfg: Config) -> dict:
    """The capabilities document: {hosted, demo, features, ai}."""
    raw = cfg.capabilities
    return {"hosted": raw.get("hosted") is True, "demo": raw.get("demo") is True,
            "features": _flags(raw.get("features")), "ai": _ai(raw.get("ai"))}

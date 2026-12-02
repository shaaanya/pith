"""How an inbox row, a note title or a lead is shown to people (never the dedupe key)."""
import re
from urllib.parse import urlsplit

ELLIPSIS = "…"
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_BLOCK = re.compile(r"^\s{0,3}(?:#{1,6}|>|[-*+])\s+")
_INLINE = re.compile(r"\*\*|__|\*|`")
_BARE_URL = re.compile(r"https?://\S+", re.I)


def clip(text: str, limit: int) -> str:
    """`text` cut to at most `limit` characters at a word boundary, with an ellipsis when cut.
    A single word longer than the limit is cut mid-word (there is no boundary to use)."""
    text = text.strip()
    if len(text) <= limit:
        return text
    room = text[:max(limit - len(ELLIPSIS), 1)]
    ends_on_word = text[len(room)].isspace()
    words = room.split()
    if not ends_on_word and len(words) > 1:
        room = room[:room.rstrip().rindex(words[-1])]
    return room.rstrip(" \t\n,;:·-–—") + ELLIPSIS


def plain(text: str) -> str:
    """Inline Markdown dropped, words kept: `**Bold** and [a link](https://x)` -> "Bold and a link".
    Mirrors `plainMd` in frontend/src/lib/format.ts."""
    t = _LINK.sub(r"\1", _IMAGE.sub("", text or ""))
    return _INLINE.sub("", _BLOCK.sub("", t)).strip()


def url_label(url: str, path_limit: int = 28) -> str:
    """A link as "host · path" ("github.com · astral-sh/uv"), without scheme, www, query or fragment."""
    p = urlsplit(url.strip())
    path = p.path.strip("/")
    if len(path) > path_limit:
        path = path[:path_limit] + ELLIPSIS
    host = p.netloc.removeprefix("www.")
    return f"{host} · {path}" if path else host


def display_title(title: str | None, limit: int = 120) -> str:
    """A note title as people should read it: plain text, a bare URL as host and path, cut at a word."""
    t = plain(" ".join((title or "").split()))
    if _BARE_URL.fullmatch(t):
        return url_label(t)
    return clip(t, limit)


def inbox_label(row, limit: int = 80) -> str:
    """URL items show the URL exactly as submitted; files their name; text a one-line excerpt."""
    payload = (row["payload_text"] or "").strip()
    if row["kind_hint"] == "url" and payload:
        return payload
    return row["original_filename"] or clip(" ".join(payload.split()), limit)


def submitted_url(row) -> str | None:
    """The URL as the user submitted it (fetch and cite this); None for non-URL items.

    canonical_url is only the dedupe key. Rows without a payload fall back to it.
    """
    canonical = row["canonical_url"]
    if not canonical:
        return None
    payload = (row["payload_text"] if "payload_text" in row.keys() else None) or ""
    return payload.strip() or canonical

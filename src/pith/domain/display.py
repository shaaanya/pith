"""How an inbox row is shown to people (never the dedupe key)."""

ELLIPSIS = "…"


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

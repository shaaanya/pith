"""What a fetched response says it is, read from the response itself and never from its host."""

from __future__ import annotations

import re

_META = re.compile(r"<meta\b[^>]*>", re.I)
_PROP = re.compile(r"""(?:property|name)\s*=\s*["']([^"']+)["']""", re.I)
_CONTENT = re.compile(r"""content\s*=\s*["']([^"']*)["']""", re.I)
_VIDEO_OBJECT = re.compile(r'"@type"\s*:\s*"VideoObject"')
_HEAD_BYTES = 200_000  # page markup that declares its type sits near the top


def declares_video(body: bytes) -> bool:
    """True when the page markup itself says its subject is a video: an og:video tag, an og:type of
    video.*, or JSON-LD VideoObject."""
    head = body[:_HEAD_BYTES].decode("utf-8", "replace")
    for tag in _META.findall(head):
        prop, content = _PROP.search(tag), _CONTENT.search(tag)
        if not prop:
            continue
        name = prop[1].lower()
        if name.startswith("og:video"):
            return True
        if name == "og:type" and content and content[1].lower().startswith("video"):
            return True
    return bool(_VIDEO_OBJECT.search(head))

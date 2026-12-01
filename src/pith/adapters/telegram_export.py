"""Telegram Desktop export importer (`result.json`).

UNVERIFIED against a real export: written from the documented format (top-level `id`,
`messages[]` with `id`, `type`, `date`, `text` as str or list of str/entity dicts,
`text_entities`, `forwarded_from`, `photo`/`file` paths relative to the export dir). Test fixture
is hand-built from that description.

One message = one submission (a URL-only message becomes a URL submission), except a short text
sent in the same second as exactly one link: it becomes that link's reason. External id
`<chat id>:<message id>` makes re-import a no-op. Service messages are skipped. Missing/escaping
media paths become a note, not a crash.
The whole JSON is loaded in memory (ponytail: use a streaming parser for multi-GB exports).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pith.adapters.telegram_comments import pair, short_text

NAME = "telegram_export"
_URL = re.compile(r"https?://\S+")
log = logging.getLogger(__name__)


@dataclass
class ImportReport:
    """Counts of what an import did."""
    submitted: int = 0
    duplicates: int = 0
    skipped: int = 0
    joined: int = 0


def flatten_text(text) -> str:
    """Telegram `text` (a string or a list of strings/entity dicts) as plain text."""
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        return "".join(t if isinstance(t, str) else str(t.get("text", "")) for t in text)
    return ""


def _urls(msg: dict) -> list[str]:
    out = []
    for e in msg.get("text_entities") or (msg["text"] if isinstance(msg.get("text"), list) else []):
        if not isinstance(e, dict):
            continue
        kind = e.get("type")
        u = e.get("href") if kind == "text_link" else e.get("text") if kind == "link" else None
        if isinstance(u, str) and _URL.fullmatch(u.strip()) and u.strip() not in out:
            out.append(u.strip())
    return out


def _load(export_json: Path) -> dict:
    try:
        data = json.loads(export_json.read_text("utf-8-sig"))  # utf-8-sig: tolerate a BOM
    except (OSError, ValueError) as e:  # missing, unreadable, empty, truncated, not UTF-8
        raise ValueError(f"not a Telegram export: {export_json}: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        raise ValueError(f"not a Telegram export: {export_json}: "
                         "expected an object with a messages list")
    return data


def _resolve_media(media, root: Path, text: str, limit: int) -> tuple[Path | None, str]:
    """-> (existing file inside the export dir or None, text with a note when it is missing).

    Files over `limit` (max_fetch_bytes) are not ingested: exports hold multi-GB videos."""
    if isinstance(media, str):
        cand = (root / media).resolve()
        if cand.is_relative_to(root) and cand.is_file():
            if cand.stat().st_size > limit:
                log.warning("telegram import: skipping %s (larger than max_fetch_bytes)", cand)
                return None, (text + f"\n[media larger than max_fetch_bytes: {media}]").strip()
            return cand, text
        return None, (text + f"\n[missing media: {media}]").strip()
    if media is not None:
        return None, (text + "\n[missing media]").strip()
    return None, text


def _content(m: dict, root: Path, since: str | None, limit: int):
    """-> (text, file path or None, context lines) for a message, or None to skip it."""
    if not isinstance(m, dict) or m.get("type") != "message" or "id" not in m:
        return None
    date = str(m.get("date", ""))
    if since and date < since:
        return None
    text = flatten_text(m.get("text")).strip()
    urls = _urls(m)
    fwd = m.get("forwarded_from")
    ctx = [f"Telegram message {date}" + (f" from {m['from']}" if m.get("from") else "")]
    if fwd:
        ctx.append(f"forwarded from {fwd}")
    media = m.get("photo") or m.get("file")
    path, text = _resolve_media(media, root, text, limit)
    if media is not None and path is None and not flatten_text(m.get("text")).strip() and not urls:
        return None  # nothing but media we cannot find
    for u in urls:  # text_link hrefs not visible in the text
        if u not in text:
            text += f"\n{u}"
    if not text and path is None:
        return None
    return text, path, ctx


def _seconds(m: dict) -> int | None:
    try:
        return int(datetime.fromisoformat(str(m.get("date"))).replace(tzinfo=timezone.utc)
                   .timestamp())
    except ValueError:
        return None


def _comments(found: list) -> tuple[dict, dict]:
    """({comment message id: link message id}, {link message id: [comment texts]}) for short
    texts sent with exactly one link."""
    comments, links = [], []
    for m, (text, path, _ctx) in found:
        at = _seconds(m)
        if at is None or path is not None or m.get("photo") or m.get("file"):
            continue
        if _urls(m) or _URL.search(text):
            links.append((m["id"], 0, at))
        elif short_text(text):
            comments.append((m["id"], 0, at))
    joins, said = pair(comments, links)[0], {}
    for m, (text, _path, _ctx) in found:
        if m["id"] in joins:
            said.setdefault(joins[m["id"]], []).append(text)
    return joins, said


def _submit(inbox, content, **kw):
    text, path, ctx = content
    if path:
        kw.pop("as_note")
        return inbox.submit(file=path, filename=path.name,
                            user_context="\n".join([*ctx, text] if text else ctx), **kw)
    return inbox.submit(text=text.strip(), user_context="\n".join(ctx), **kw)


def import_export(inbox, export_json: Path, *, since: str | None = None,
                  fetch_urls: bool = False) -> ImportReport:
    """Submit every message of a Telegram Desktop export; re-importing is a no-op.

    By default URL-only messages stay notes (URL verbatim, never fetched). fetch_urls=True
    fetches them as untrusted (adapter telegram_export): public addresses only, see netguard.
    """
    export_json = Path(export_json)
    data = _load(export_json)
    root = export_json.parent.resolve()
    chat = data.get("id", data.get("name", "chat"))
    rep = ImportReport()
    found = []
    for m in data["messages"]:
        content = _content(m, root, since, inbox.cfg.max_fetch_bytes)
        if content is None:
            rep.skipped += 1
        else:
            found.append((m, content))
    joins, said = _comments(found)
    for m, content in found:
        if m["id"] in joins:
            rep.joined += 1
            continue
        r = _submit(inbox, content, as_note=not fetch_urls,
                    adapter=NAME, external_id=f"{chat}:{m['id']}")
        if m["id"] in said:  # this adapter's user_context is provenance; a note is the reason
            for iid in r.ids or (r.id,):
                inbox.add_note(iid, "\n\n".join(said[m["id"]]))
        if r.duplicate_of:
            rep.duplicates += 1
        else:
            rep.submitted += 1
    return rep

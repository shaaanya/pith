"""Submissions that are really many submissions: a list of links, a bookmarks export, a link file, a zip.

`split(text, file, filename)` -> a list of child kwargs for `Inbox.submit`, or None when the input is one
thing. Called by `Inbox.submit` for every channel, so the dashboard, CLI, folders and chat bots behave the same.
Children are never split again (a single URL is not a list), so channels that already split (fs, Telegram) are
unaffected."""
from __future__ import annotations

import email
import email.policy
import html as htmllib
import io
import plistlib
import re
import zipfile
from pathlib import Path

MAX_LINKS = 200
MAX_ZIP_MEMBERS = 50
MAX_MEMBER_BYTES = 50 * 1024 * 1024
MAX_ZIP_TOTAL = 200 * 1024 * 1024
_LINK_FILE_MAX = 2 * 1024 * 1024
_URL = re.compile(r"https?://\S+")
_HREF = re.compile(r'<a\s[^>]*?href\s*=\s*"(https?://[^"]+)"', re.I)
_ARCHIVES = (".zip", ".gz", ".tar", ".7z", ".rar", ".tgz")


def _bytes(file: Path | bytes, limit: int) -> bytes | None:
    if isinstance(file, bytes):
        return file if len(file) <= limit else None
    try:
        return file.read_bytes() if file.stat().st_size <= limit else None
    except OSError:
        return None


def link_lines(text: str) -> list[str] | None:
    """Two or more lines that are all URLs -> the URLs; anything else -> None."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[:MAX_LINKS] if len(lines) >= 2 and all(_URL.fullmatch(ln) for ln in lines) else None


def _file_links(data: bytes, name: str) -> list[str] | None:
    ext = Path(name).suffix.lower()
    try:
        if ext == ".webloc":
            u = plistlib.loads(data).get("URL")
            return [u] if isinstance(u, str) and _URL.fullmatch(u) else None
        text = data.decode("utf-8-sig")
    except (ValueError, plistlib.InvalidFileException):
        return None
    if ext == ".url":
        m = re.search(r"^URL=(\S+)\s*$", text, re.M)
        return [m[1]] if m and _URL.fullmatch(m[1]) else None
    if ext in (".html", ".htm") and "NETSCAPE-Bookmark-file" in text[:1024]:
        found = list(dict.fromkeys(htmllib.unescape(u) for u in _HREF.findall(text)))
        return found[:MAX_LINKS] or None
    if ext in (".txt", ".md"):
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return lines[:MAX_LINKS] if lines and all(_URL.fullmatch(ln) for ln in lines) else None
    return None


def _zip_members(data: bytes) -> list[tuple[str, bytes]] | None:
    """Files inside a zip, read into memory under hard caps (declared sizes AND bytes actually read).
    Nothing is extracted to disk, so a hostile member path cannot escape anywhere. All or nothing: if any real
    member would be dropped (cap, encrypted, nested archive) the zip stays one stored item, never silently cut."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return None
    out, total = [], 0
    with zf:
        for info in zf.infolist():
            base = Path(info.filename).name
            if info.is_dir() or not base or base.startswith(".") or "__MACOSX" in info.filename:
                continue  # junk, not content
            if (base.lower().endswith(_ARCHIVES) or info.flag_bits & 0x1 or info.file_size > MAX_MEMBER_BYTES
                    or len(out) >= MAX_ZIP_MEMBERS or total + info.file_size > MAX_ZIP_TOTAL):
                return None  # a real file we would drop: keep the zip as one stored item instead
            with zf.open(info) as f:
                body = f.read(MAX_MEMBER_BYTES + 1)  # headers can lie: cap the real read too
            total += len(body)
            if len(body) > MAX_MEMBER_BYTES or total > MAX_ZIP_TOTAL:
                return None
            if body:
                out.append((base, body))
    return out or None


def split(text: str | None, file: Path | bytes | None, filename: str | None) -> list[dict] | None:
    """Child submissions (kwargs for `Inbox.submit`) or None when it is one item."""
    if text is not None:
        urls = link_lines(text)
        return [{"text": u} for u in urls] if urls else None
    name = filename or (file.name if isinstance(file, Path) else "")
    ext = Path(name).suffix.lower()
    if ext == ".zip":
        data = _bytes(file, MAX_ZIP_TOTAL)
        members = _zip_members(data) if data else None
        return [{"file": body, "filename": n} for n, body in members] if members else None
    if ext in (".url", ".webloc", ".txt", ".md", ".html", ".htm"):
        data = _bytes(file, _LINK_FILE_MAX)
        urls = _file_links(data, name) if data else None
        # a one-link .url/.webloc is "a list of one": the link, not the file, is what the user saved
        if urls and (len(urls) > 1 or ext in (".url", ".webloc")):
            return [{"text": u} for u in urls]
    return None


MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
_SKIP_TYPES = ("application/pkcs7-signature", "application/x-pkcs7-signature", "message/rfc822")


def eml_attachments(file: Path | bytes, filename: str | None) -> tuple[str, list[tuple[str, bytes]]]:
    """(subject, [(filename, bytes)]) for a `.eml`; empty when it is not one or has no real attachments.
    Signatures, nested messages and tiny inline images (logos) are not attachments worth keeping."""
    name = filename or (file.name if isinstance(file, Path) else "")
    if not name.lower().endswith(".eml"):
        return "", []
    data = _bytes(file, MAX_ATTACHMENT_BYTES * 2)
    if not data:
        return "", []
    try:
        msg = email.message_from_bytes(data, policy=email.policy.default)
        out = []
        for part in msg.iter_attachments():
            fn, kind = part.get_filename(), part.get_content_type()
            body = part.get_payload(decode=True) or b""
            if (not fn or kind in _SKIP_TYPES or fn.lower().endswith(".p7s") or not body
                    or len(body) > MAX_ATTACHMENT_BYTES
                    or (kind.startswith("image/") and len(body) < 10_000)):
                continue
            out.append((Path(fn).name, body))
        return str(msg["Subject"] or "").strip(), out[:MAX_ATTACHMENTS]
    except (ValueError, LookupError):
        return "", []

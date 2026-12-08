"""Ask as an NDJSON stream: the retrieved excerpts first, then the answer.

Lines: {"type":"retrieved", ...Answer} as soon as retrieval is done, then
{"type":"answer", ...Answer}. Once the headers are out an error can no longer change the status,
so it becomes a final {"type":"error","message":...} line. When the browser has gone (a write
fails, or the socket reads EOF) no further answer backend is tried.
"""
from __future__ import annotations

import json
import select
import socket
import sys

from pith import access
from pith.dashboard import api
from pith.retrieval import ask as ask_mod

NDJSON = "application/x-ndjson"


def wants_stream(h) -> bool:
    """True when the request asks for NDJSON in its Accept header."""
    return NDJSON in (h.headers.get("Accept") or "")


def _gone(conn) -> bool:
    """True once the peer has closed its side (readable with no bytes) or the socket errors."""
    try:
        readable, _, _ = select.select([conn], [], [], 0)
        return bool(readable) and conn.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


class _Lines:  # pylint: disable=too-few-public-methods  # one-method line writer
    """Writes one JSON object per line and remembers whether the peer is still there."""

    def __init__(self, h):
        self.h, self.ok = h, True

    def send(self, obj: dict) -> bool:
        """Write `obj` as a line; False (and stay False) once a write fails."""
        if not self.ok:
            return False
        try:
            self.h.wfile.write(json.dumps(obj).encode() + b"\n")
            self.h.wfile.flush()
        except OSError:
            self.ok = False
        return self.ok

    def gone(self) -> bool:
        """True when the client stopped listening."""
        if self.ok and _gone(self.h.connection):
            self.ok = False
        return not self.ok


def ask(h, svc, q, scope=None) -> None:
    """Stream an answer to `q` on handler `h`. ValueError (bad question) and KeyError (unknown
    shelf or group in `scope`) are raised before any header is sent, so they stay a plain 400
    or 404."""
    question = api.ask_question(q)
    if scope is not None:
        access.resolve(svc, scope)
    h.start_stream(NDJSON)
    out = _Lines(h)
    try:
        a = ask_mod.retrieve(svc, question, scope=scope)
        if not out.send({"type": "retrieved", **api.ask_view(svc, a)}):
            return
        ask_mod.answer(svc, a, stop=out.gone)
        out.send({"type": "answer", **api.ask_view(svc, a)})
    except Exception as e:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        print(f"dashboard: ask stream: {type(e).__name__}: {e}", file=sys.stderr)
        out.send({"type": "error", "message": "Pith could not finish this answer."})


def send_blob(h, svc, sha: str) -> None:
    """Stream a stored blob (inline only for safe image types)."""
    path, ctype, inline = api.blob(svc, sha)
    h.send_response(200)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(path.stat().st_size))
    disposition = "inline" if inline else "attachment"
    h.send_header("Content-Disposition", f'{disposition}; filename="{sha[:16]}"')
    h.security_headers()
    h.end_headers()
    if h.command == "HEAD":
        return
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.wfile.write(chunk)

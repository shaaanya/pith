"""Per-job memo of paid model replies: a retry of the same job reuses them instead of paying again.

Scope is one job id. A reprocess or heal makes a new job, so it still calls the model."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path

from pith.jobs import current
from pith.providers.ports import EmbedResult, GenResult, Usage
from pith.store.db import transaction

conn_var: ContextVar = ContextVar("memo_conn", default=None)
MAX_AGE = 7 * 86400


@contextmanager
def scope(conn: sqlite3.Connection):
    """Let paid calls made in this block (same thread) use the memo of the job being processed."""
    tok = conn_var.set(conn)
    try:
        yield
    finally:
        conn_var.reset(tok)


def get_or_compute(conn: sqlite3.Connection, job_id: str, key: str, fn,
                   codec=(json.dumps, json.loads)):
    """The stored value for (job_id, key), else fn() stored in its own short transaction first.
    No transaction is open while fn runs."""
    enc, dec = codec
    row = conn.execute("SELECT value FROM job_memo WHERE job_id=? AND key=?",
                       (job_id, key)).fetchone()
    if row is not None:
        return dec(row["value"])
    out = fn()
    with transaction(conn):
        conn.execute("INSERT OR REPLACE INTO job_memo(job_id, key, value, created_at)"
                     " VALUES (?,?,?,?)",
                     (job_id, key, enc(out), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
    return out


def key_of(kind: str, backend, *parts) -> str:
    """Call kind + SHA-256 of the backend identity and the exact input."""
    h = hashlib.sha256(json.dumps([backend.name, getattr(backend, "model", None), *parts],
                                  sort_keys=True, default=str).encode())
    return f"{kind}:{h.hexdigest()}"


def paid(kind: str, backend, parts: list, fn, codec=(json.dumps, json.loads)):
    """fn() through the memo of the job being processed; plain fn() outside a job or scope."""
    conn, cur = conn_var.get(), current.get()
    if conn is None or cur is None or conn.in_transaction:
        return fn()
    return get_or_compute(conn, cur[0], key_of(kind, backend, *parts), fn, codec)


def _gen_enc(r: GenResult) -> str:
    return json.dumps(asdict(r))


def _gen_dec(s: str) -> GenResult:
    d = json.loads(s)
    return GenResult(**{**d, "usage": Usage(**d["usage"]) if d.get("usage") else None})


def _emb_dec(s: str) -> EmbedResult:
    d = json.loads(s)
    return EmbedResult(**{**d, "usage": Usage(**d["usage"]) if d.get("usage") else None})


def generate(backend, messages, *, json_schema=None, max_tokens=None) -> GenResult:
    """backend.generate through the memo."""
    return paid("generate", backend, [messages, json_schema, max_tokens],
                lambda: backend.generate(messages, json_schema=json_schema, max_tokens=max_tokens),
                (_gen_enc, _gen_dec))


def describe(backend, images: list[Path], prompt: str, *, max_tokens=None) -> str:
    """backend.describe through the memo; images are keyed by content hash."""
    def digest():
        return [hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in images]
    if conn_var.get() is None or current.get() is None:
        return backend.describe(images, prompt, max_tokens=max_tokens)
    return paid("describe", backend, [digest(), prompt, max_tokens],
                lambda: backend.describe(images, prompt, max_tokens=max_tokens))


def embed(backend, texts: list[str]) -> EmbedResult:
    """backend.embed through the memo."""
    return paid("embed", backend, [texts], lambda: backend.embed(texts),
                (lambda r: json.dumps(asdict(r)), _emb_dec))


def forget(conn: sqlite3.Connection, job_id: str) -> None:
    """Drop a finished job's rows (call inside the transaction that finishes it)."""
    conn.execute("DELETE FROM job_memo WHERE job_id=?", (job_id,))


def prune(conn: sqlite3.Connection, max_age: float = MAX_AGE) -> None:
    """Drop rows older than max_age seconds."""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - max_age))
    with transaction(conn):
        conn.execute("DELETE FROM job_memo WHERE created_at < ?", (cutoff,))

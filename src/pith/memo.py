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
from pith.providers.ports import Described, EmbedResult, GenResult, Usage
from pith.store.db import transaction

conn_var: ContextVar = ContextVar("memo_conn", default=None)
log_var: ContextVar = ContextVar("memo_log", default=None)
MAX_AGE = 7 * 86400


@contextmanager
def scope(conn: sqlite3.Connection):
    """Let paid calls made in this block (same thread) use the memo of the job being processed."""
    tok = conn_var.set(conn)
    try:
        with track():
            yield
    finally:
        conn_var.reset(tok)


@contextmanager
def track():
    """Yield the list that records (key, replayed) of every `generate` reply made in this block
    (same thread). A tracker already open is shared, so indexes taken with `len()` stay valid."""
    log = log_var.get()
    if log is not None:
        yield log
        return
    log = []
    tok = log_var.set(log)
    try:
        yield log
    finally:
        log_var.reset(tok)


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
    _store(conn, job_id, {key: enc(out)})
    return out


def _store(conn: sqlite3.Connection, job_id: str, values: dict[str, str]) -> None:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with transaction(conn):
        conn.executemany("INSERT OR REPLACE INTO job_memo(job_id, key, value, created_at)"
                         " VALUES (?,?,?,?)", [(job_id, k, v, now) for k, v in values.items()])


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


def generate(backend, messages, *, json_schema=None, max_tokens=None) -> GenResult:
    """backend.generate through the memo. The reply is recorded in the open `track()` list."""
    called = []

    def call():
        called.append(1)
        return backend.generate(messages, json_schema=json_schema, max_tokens=max_tokens)
    out = paid("generate", backend, [messages, json_schema, max_tokens], call, (_gen_enc, _gen_dec))
    if (log := log_var.get()) is not None:
        log.append((key_of("generate", backend, messages, json_schema, max_tokens), not called))
    return out


def last_key() -> str | None:
    """Memo key of the most recent `generate` reply recorded in the open `track()` list."""
    log = log_var.get()
    return log[-1][0] if log else None


def discard_keys(keys) -> None:
    """Drop memo rows of the current job by key, so a retry asks the model again instead of
    replaying a reply the caller rejected. No-op outside a job or scope or for an absent key."""
    conn, cur = conn_var.get(), current.get()
    keys = list(dict.fromkeys(k for k in keys if k))
    if not keys or conn is None or cur is None or conn.in_transaction:
        return
    with transaction(conn):
        conn.executemany("DELETE FROM job_memo WHERE job_id=? AND key=?",
                         [(cur[0], k) for k in keys])


def discard(backend, messages, *, json_schema=None, max_tokens=None) -> None:
    """Drop the memo row of one `generate` call whose reply the caller rejected."""
    discard_keys([key_of("generate", backend, messages, json_schema, max_tokens)])


def _desc_enc(d: str) -> str:
    u = getattr(d, "usage", None)
    return json.dumps({"text": str(d), "usage": asdict(u) if u else None})


def _desc_dec(s: str) -> Described:
    d = json.loads(s)
    if isinstance(d, str):  # rows stored before usage was kept
        return Described(d)
    return Described(d["text"], Usage(**d["usage"]) if d.get("usage") else None)


def describe(backend, images: list[Path], prompt: str, *, max_tokens=None) -> str:
    """backend.describe through the memo; images are keyed by content hash."""
    def digest():
        return [hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in images]
    if conn_var.get() is None or current.get() is None:
        return backend.describe(images, prompt, max_tokens=max_tokens)
    return paid("describe", backend, [digest(), prompt, max_tokens],
                lambda: backend.describe(images, prompt, max_tokens=max_tokens),
                (_desc_enc, _desc_dec))


def embed(backend, texts: list[str]) -> EmbedResult:
    """backend.embed through the memo, one row per text: a retry that batches the same texts
    differently (items saved again under new ids) still reuses every vector already paid for.
    `usage` covers only the texts sent now."""
    conn, cur = conn_var.get(), current.get()
    if not texts or conn is None or cur is None or conn.in_transaction:
        return backend.embed(texts)
    keys = [key_of("embed", backend, t) for t in texts]
    have = {r[0]: json.loads(r[1]) for r in conn.execute(
        f"SELECT key, value FROM job_memo WHERE job_id=? AND key IN ({','.join('?' * len(keys))})",
        (cur[0], *keys))}
    todo = list(dict.fromkeys(t for t, k in zip(texts, keys) if k not in have))
    usage = None
    if todo:
        res = backend.embed(todo)
        usage = res.usage
        fresh = {key_of("embed", backend, t): {"model_id": res.model_id, "vector": v}
                 for t, v in zip(todo, res.vectors)}
        _store(conn, cur[0], {k: json.dumps(v) for k, v in fresh.items()})
        have.update(fresh)
    got = [have[k] for k in keys]
    return EmbedResult(got[0]["model_id"], [g["vector"] for g in got], usage)


def forget(conn: sqlite3.Connection, job_id: str) -> None:
    """Drop a finished job's rows (call inside the transaction that finishes it)."""
    conn.execute("DELETE FROM job_memo WHERE job_id=?", (job_id,))


def prune(conn: sqlite3.Connection, max_age: float = MAX_AGE) -> None:
    """Drop rows older than max_age seconds."""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - max_age))
    with transaction(conn):
        conn.execute("DELETE FROM job_memo WHERE created_at < ?", (cutoff,))

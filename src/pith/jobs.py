"""Durable job queue: leases, retries with backoff, and processing events."""
from __future__ import annotations

import sqlite3
import time
from contextvars import ContextVar
from dataclasses import dataclass

from pith.config import Config
from pith.ids import new_id, utcnow
from pith.store.db import transaction

_BACKOFF_BASE, _BACKOFF_CAP = 5, 3600  # seconds
# (job_id, worker_id, attempts) of the job the current thread is processing; set by the Worker
current: ContextVar = ContextVar("current_job", default=None)


class LeaseLost(RuntimeError):
    """The job this thread is processing is no longer leased to it."""


def require_lease(conn: sqlite3.Connection) -> None:
    """Inside a write transaction: raise LeaseLost unless the job being processed is still running
    under this worker and attempt. A no-op for callers outside a Worker (library use, tests)."""
    cur = current.get()
    if cur is not None and conn.execute(
            "SELECT 1 FROM jobs WHERE id=? AND worker_id=? AND attempts=? AND state='running'",
            cur).fetchone() is None:
        raise LeaseLost("lost the lease: the job now belongs to another worker; result discarded")


def _at(offset: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + offset))


def log_event(conn: sqlite3.Connection, inbox_id: str, job_id: str | None,  # pylint: disable=too-many-arguments,too-many-positional-arguments  # table columns
              stage: str, level: str = "info", detail: str | None = None) -> None:
    """Append a row to processing_events (one column per argument; widely called)."""
    conn.execute(
        "INSERT INTO processing_events(inbox_id, job_id, at, stage, status, detail)"
        " VALUES (?,?,?,?,?,?)",
        (inbox_id, job_id, utcnow(), stage, level, detail),
    )


@dataclass
class Job:
    """A claimed unit of work."""

    id: str
    inbox_id: str
    kind: str
    attempts: int
    delivery_id: str | None = None  # set for kind="connector"


class JobQueue:
    """SQLite-backed queue with lease-based claiming (safe for concurrent workers)."""

    def __init__(self, conn: sqlite3.Connection, cfg: Config):
        self.conn, self.cfg = conn, cfg

    def enqueue_delivery(self, inbox_id: str, delivery_id: str, max_attempts: int) -> str:
        """A connector job for one delivery, with that connector's own attempt limit."""
        jid = new_id()
        self.conn.execute(
            "INSERT INTO jobs(id, inbox_id, kind, delivery_id, max_attempts) VALUES (?,?,?,?,?)",
            (jid, inbox_id, "connector", delivery_id, max_attempts))
        return jid

    def enqueue(self, inbox_id: str, kind: str = "process") -> str:
        """Insert a pending job unless a pending/running one of this kind exists (then return its id)."""
        with transaction(self.conn):
            live = self.conn.execute(
                "SELECT id FROM jobs WHERE inbox_id=? AND kind=? AND state IN ('pending','running')",
                (inbox_id, kind)
            ).fetchone()
            if live:
                return live["id"]
            jid = new_id()
            self.conn.execute("INSERT INTO jobs(id, inbox_id, kind) VALUES (?,?,?)",
                              (jid, inbox_id, kind))
            return jid

    def claim(self, worker_id: str, kinds: tuple[str, ...] | None = None) -> Job | None:
        """Lease the oldest runnable pending job (of one of `kinds`, when given) to `worker_id`."""
        with transaction(self.conn):
            now = utcnow()
            self._reclaim(now)
            marks = ",".join("?" * len(kinds)) if kinds else ""
            row = self.conn.execute(
                "SELECT id, inbox_id, kind, attempts, delivery_id FROM jobs WHERE state='pending'"
                " AND (run_after IS NULL OR run_after<=?)" + (f" AND kind IN ({marks})" if kinds else "")
                + " ORDER BY id LIMIT 1", (now, *(kinds or ()))
            ).fetchone()
            if row is None:
                return None
            self.conn.execute(
                "UPDATE jobs SET state='running', attempts=attempts+1, worker_id=?,"
                " lease_expires_at=? WHERE id=?",
                (worker_id, _at(self.cfg.lease_seconds), row["id"]),
            )
            return Job(row["id"], row["inbox_id"], row["kind"], row["attempts"] + 1,
                       row["delivery_id"])

    def heartbeat(self, job_id: str, worker_id: str | None = None) -> None:
        """Extend the lease of a running job (only if still leased to `worker_id`, when given)."""
        self.conn.execute(
            "UPDATE jobs SET lease_expires_at=? WHERE id=? AND state='running'"
            " AND (? IS NULL OR worker_id=?)",
            (_at(self.cfg.lease_seconds), job_id, worker_id, worker_id),
        )

    def complete(self, job_id: str, worker_id: str | None = None) -> bool:
        """False if the job is no longer running under this worker (stale completion ignored)."""
        cur = self.conn.execute(
            "UPDATE jobs SET state='done', lease_expires_at=NULL, last_error=NULL"
            " WHERE id=? AND state='running' AND (? IS NULL OR worker_id=?)",
            (job_id, worker_id, worker_id)
        )
        return cur.rowcount == 1

    def fail(self, job_id: str, error: str, worker_id: str | None = None) -> str:
        """'retry' | 'dead' | 'stale' (job not running under this worker; nothing changed)."""
        with transaction(self.conn):
            row = self.conn.execute(
                "SELECT attempts, max_attempts FROM jobs WHERE id=? AND state='running'"
                " AND (? IS NULL OR worker_id=?)",
                (job_id, worker_id, worker_id),
            ).fetchone()
            if row is None:
                return "stale"
            attempts = row[0]
            if attempts >= (row[1] or self.cfg.max_attempts):
                self.conn.execute(
                    "UPDATE jobs SET state='failed', last_error=?, lease_expires_at=NULL"
                    " WHERE id=?", (error, job_id),
                )
                return "dead"
            delay = min(_BACKOFF_BASE * 2 ** (attempts - 1), _BACKOFF_CAP)
            self.conn.execute(
                "UPDATE jobs SET state='pending', last_error=?, lease_expires_at=NULL,"
                " run_after=? WHERE id=?",
                (error, _at(delay), job_id),
            )
            return "retry"

    def defer(self, job_id: str, reason: str, delay: float, worker_id: str | None = None) -> bool:
        """Put a running job back for `delay` seconds and allow it one more attempt, so waiting
        costs no retry. `attempts` still counts up: it stays unique per run. False if stale."""
        cur = self.conn.execute(
            "UPDATE jobs SET state='pending', last_error=?, lease_expires_at=NULL, run_after=?,"
            " max_attempts=COALESCE(max_attempts, ?)+1"
            " WHERE id=? AND state='running' AND (? IS NULL OR worker_id=?)",
            (reason, _at(delay), self.cfg.max_attempts, job_id, worker_id, worker_id))
        return cur.rowcount == 1

    def reclaim_expired(self) -> int:
        """Requeue (or fail) every job whose lease expired; returns how many."""
        with transaction(self.conn):
            return self._reclaim(utcnow())

    def _reclaim(self, now: str) -> int:
        """Expired leases go back to pending; a job that already used all attempts dies instead."""
        n = 0
        for r in self.conn.execute(
            "SELECT id, inbox_id, attempts, kind, delivery_id, max_attempts FROM jobs WHERE state='running'"
            " AND lease_expires_at<=?", (now,)
        ).fetchall():
            n += 1
            if r["kind"] == "connector":
                # the program may already have run: never retry silently, and the inbox row stays
                # `routed` (the delivery carries the failure)
                err = "lease expired (worker died or the delivery outlived its lease)"
                self.conn.execute("UPDATE jobs SET state='failed', last_error=?,"
                                  " lease_expires_at=NULL WHERE id=?", (err, r["id"]))
                self.conn.execute("UPDATE deliveries SET status='failed', detail=?, updated_at=?"
                                  " WHERE id=?", (err, now, r["delivery_id"]))
                log_event(self.conn, r["inbox_id"], r["id"], "dead", "error", err)
            elif r["attempts"] >= (r["max_attempts"] or self.cfg.max_attempts):
                err = "lease expired after max attempts"
                self.conn.execute("UPDATE jobs SET state='failed', last_error=?,"
                                  " lease_expires_at=NULL WHERE id=?", (err, r["id"]))
                self.conn.execute("UPDATE inbox_items SET status='failed', error=?, updated_at=?"
                                  " WHERE id=?", (err, now, r["inbox_id"]))
                log_event(self.conn, r["inbox_id"], r["id"], "dead", "error", err)
            else:
                self.conn.execute("UPDATE jobs SET state='pending', lease_expires_at=NULL"
                                  " WHERE id=?", (r["id"],))
                log_event(self.conn, r["inbox_id"], r["id"], "lease_expired", "warning",
                          "lease expired, requeued")
        return n

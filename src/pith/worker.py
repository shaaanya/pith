"""Worker: claims queued jobs, runs the processor with a heartbeat, records the outcome."""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from pith import locks, memo
from pith.domain.models import Status
from pith.inbox.service import Inbox
from pith.jobs import JobQueue, current, log_event
from pith.store.db import connect, transaction

log = logging.getLogger(__name__)


@dataclass
class Processed:
    """The item was processed successfully."""


@dataclass
class NeedsClarification:
    """The item cannot proceed without user input."""
    reason: str


@dataclass
class Failed:
    """Processing failed; the job may be retried."""
    error: str


@dataclass
class Deferred:
    """Capacity is not available yet: run again after `delay` seconds without using up a retry."""
    reason: str
    delay: float


Outcome = Processed | NeedsClarification | Failed | Deferred
Processor = Callable[[str], Outcome]


def _outcome_label(out: Outcome) -> str:
    """The outcome for a log line: its name and, for a failure, the error class only (messages can hold user content)."""
    if isinstance(out, Failed):
        return "failed " + out.error.split(":", 1)[0]
    if isinstance(out, Deferred):
        return "deferred"
    return "processed" if isinstance(out, Processed) else "needs_clarification"


class Worker:  # pylint: disable=too-many-instance-attributes  # wiring record
    """Runs one job at a time from the queue, keeping its lease alive meanwhile.

    A worker serves one lane: the job kinds in `kinds`. `connectors.deliver.DeliveryWorker` serves
    the `connector` lane, so a slow plugin never queues behind notes (or the reverse)."""

    kinds: tuple[str, ...] = ("process",)

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments  # wiring record
    def __init__(self, conn: sqlite3.Connection, inbox: Inbox, queue: JobQueue,
                 processor: Processor, worker_id: str | None = None):
        self.conn, self.inbox, self.queue = conn, inbox, queue
        self.processor, self.worker_id = processor, worker_id or locks.new_worker_id()
        self.heartbeat_seconds = queue.cfg.lease_seconds / 3
        self.max_runtime: float = queue.cfg.max_runtime
        self.watchdog: Callable[[str], None] | None = None

    def _heartbeat_loop(self, job_id: str, done: threading.Event) -> None:
        # own connection: a sqlite connection must not be shared with an in-flight
        # transaction on another thread
        q = JobQueue(connect(self.queue.cfg.db_path), self.queue.cfg)
        start = time.monotonic()
        while not done.wait(self.heartbeat_seconds):
            if self.max_runtime and time.monotonic() - start > self.max_runtime:
                self._timed_out(q, job_id)
                break
            try:
                q.heartbeat(job_id, self.worker_id)
            except sqlite3.OperationalError:
                log.warning("heartbeat failed for %s", job_id, exc_info=True)
        q.conn.close()

    def _timed_out(self, q: JobQueue, job_id: str) -> None:
        """Past max_runtime: stop extending the lease (recovery requeues the job), record the
        attempt as timed out once, and tell the supervisor's watchdog."""
        try:
            row = q.conn.execute("SELECT inbox_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row:
                log_event(q.conn, row["inbox_id"], job_id, "timed_out", "warning",
                          f"{self.worker_id} exceeded max_runtime of {self.max_runtime}s")
        except sqlite3.OperationalError:
            log.warning("could not record timeout for %s", job_id, exc_info=True)
        if self.watchdog:
            self.watchdog(job_id)

    def run_once(self) -> bool:
        """Claim and process one job. -> False when the queue is empty."""
        job = self.queue.claim(self.worker_id, self.kinds)
        if job is None:
            return False
        self._begin(job)
        # Lease is kept alive by a daemon thread heartbeating every lease_seconds/3 while the
        # processor runs.
        done = threading.Event()
        hb = threading.Thread(target=self._heartbeat_loop, args=(job.id, done), daemon=True)
        hb.start()
        token = current.set((job.id, self.worker_id, job.attempts))
        try:
            out = self._run(job)
        except Exception as e:  # pylint: disable=broad-exception-caught  # noqa: BLE001
            # any processor bug becomes a retryable failure
            out = Failed(f"{type(e).__name__}: {e}")
        finally:
            current.reset(token)
            done.set()
            hb.join()
        self._finish(job, out)
        return True

    def _begin(self, job) -> None:
        """A job was claimed: mark the item as being processed."""
        self.inbox.set_status(job.inbox_id, Status.PROCESSING)
        self.conn.execute("UPDATE inbox_items SET attempts=? WHERE id=?",
                          (job.attempts, job.inbox_id))
        log_event(self.conn, job.inbox_id, job.id, "claimed", "info", self.worker_id)

    def _run(self, job):
        """The work of one claimed job; the process lane hands the inbox id to the processor."""
        return self.processor(job.inbox_id)

    def _finish(self, job, out: Outcome) -> None:
        """Job state, inbox status and event commit together or not at all."""
        wid, iid = self.worker_id, job.inbox_id
        log.info("job %s item %s attempt %d: %s", job.id, iid, job.attempts, _outcome_label(out))
        with transaction(self.conn):
            if isinstance(out, (Processed, NeedsClarification)):
                if not self.queue.complete(job.id, wid):
                    self._stale(job)
                    return
                memo.forget(self.conn, job.id)
                if isinstance(out, Processed):
                    self.inbox.set_status(iid, Status.PROCESSED)
                    log_event(self.conn, iid, job.id, "processed")
                else:
                    self.inbox.set_status(iid, Status.NEEDS_CLARIFICATION, out.reason)
                    log_event(self.conn, iid, job.id, "needs_clarification", "info", out.reason)
            elif isinstance(out, Deferred):
                if not self.queue.defer(job.id, out.reason, out.delay, wid):
                    self._stale(job)
                    return
                self.inbox.set_status(iid, Status.PENDING, out.reason)
                log_event(self.conn, iid, job.id, "deferred", "info", out.reason)
            else:
                verdict = self.queue.fail(job.id, out.error, wid)
                if verdict == "stale":
                    self._stale(job)
                    return
                dead = verdict == "dead"
                if dead:
                    memo.forget(self.conn, job.id)
                self.inbox.set_status(iid, Status.FAILED if dead else Status.PENDING, out.error)
                log_event(self.conn, iid, job.id, verdict, "error" if dead else "warning",
                          out.error)

    def _stale(self, job) -> None:
        log_event(self.conn, job.inbox_id, job.id, "stale_completion", "warning",
                  f"{self.worker_id} lost its lease; result discarded")

    def run_forever(self, poll_seconds: float = 2.0, stop: threading.Event | None = None,
                    watchdog: Callable[[str], None] | None = None) -> None:
        """Poll the queue until `stop` is set, sleeping poll_seconds when idle. `watchdog(job_id)`
        is called from the heartbeat thread when a job outlives max_runtime, so a supervisor can
        exit the process after a grace period."""
        stop = stop or threading.Event()
        memo.prune(self.conn)
        self.watchdog = watchdog or self.watchdog
        while not stop.is_set():
            try:
                busy = self.run_once()
            except sqlite3.OperationalError:
                log.warning("worker db error", exc_info=True)
                busy = False
            if not busy:
                stop.wait(poll_seconds)

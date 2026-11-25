"""The connector lane: claims `connector` jobs, hands each delivery to its transport, records the result.

Separate from the note worker so a 15-minute plugin never delays note processing, and a flood of
notes never delays a trigger. Both use the same queue, lease and heartbeat code.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable

from pith.connectors.ports import ENVELOPE_VERSION, Delivery, Envelope, Transport
from pith.connectors.registry import build_transport
from pith.connectors.router import Connector, Router
from pith.inbox.service import Inbox
from pith.jobs import JobQueue, log_event
from pith.store import deliveries
from pith.store.db import transaction
from pith.worker import Failed, Worker

_DETAIL = 500


class DeliveryWorker(Worker):
    """A Worker for the `connector` lane. The inbox row stays `routed`; the delivery holds the status."""

    kinds = ("connector",)

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments  # wiring record
    def __init__(self, conn: sqlite3.Connection, inbox: Inbox, queue: JobQueue, router: Router,
                 transports: Callable[[Connector], Transport] | None = None,
                 worker_id: str | None = None):
        super().__init__(conn, inbox, queue, lambda _inbox_id: Failed("not a note job"), worker_id)
        self.router = router
        self.transports = transports or (lambda c: build_transport(c.spec))

    def _begin(self, job) -> None:
        deliveries.set_status(self.conn, job.delivery_id, "running", attempts=job.attempts)
        log_event(self.conn, job.inbox_id, job.id, "claimed", "info", self.worker_id)

    def _envelope(self, row: sqlite3.Row, delivery: sqlite3.Row) -> Envelope:
        kind, sha = row["kind_hint"], row["blob_sha256"]
        return Envelope(
            v=ENVELOPE_VERSION, event=delivery["event"], delivery_id=delivery["id"],
            connector=delivery["connector"], adapter=row["adapter"], platform=row["platform"],
            kind=kind, text=row["payload_text"], url=row["payload_text"] if kind == "url" else None,
            user_context=row["user_context"],
            file=str(self.inbox.blobs.path(sha).resolve()) if sha else None,
            submitted_at=row["submitted_at"])

    def _run(self, job) -> Delivery:
        delivery = deliveries.get(self.conn, job.delivery_id)
        try:
            connector = self.router.get(delivery["connector"])
        except KeyError:
            return Delivery("failed", f"connector {delivery['connector']!r} is no longer in the config")
        try:
            env = self._envelope(self.inbox.get(job.inbox_id), delivery)
            return self.transports(connector).deliver(env)
        except Exception as e:  # pylint: disable=broad-exception-caught  # a plugin must never kill the lane
            return Delivery("failed", f"{type(e).__name__}: {e}"[:_DETAIL])

    def _finish(self, job, out) -> None:
        """Delivery status, job state and event commit together or not at all."""
        if isinstance(out, Failed):  # an exception from the lane itself
            out = Delivery("failed", out.error[:_DETAIL])
        iid, did = job.inbox_id, job.delivery_id
        with transaction(self.conn):
            name = deliveries.get(self.conn, did)["connector"]
            if out.status == "ok":
                if not self.queue.complete(job.id, self.worker_id):
                    self._stale(job)
                    return
                deliveries.set_status(self.conn, did, "done", out.detail, out.data)
                log_event(self.conn, iid, job.id, f"connector:{name}", "info", out.detail)
                return
            verdict = self.queue.fail(job.id, out.detail, self.worker_id)
            if verdict == "stale":
                self._stale(job)
                return
            dead = verdict == "dead"
            deliveries.set_status(self.conn, did, "failed" if dead else "pending", out.detail, out.data)
            log_event(self.conn, iid, job.id, f"connector:{name}" if dead else verdict,
                      "error" if dead else "warning", out.detail)

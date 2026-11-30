"""Re-run the notes model for items that were saved without it, once it can answer again.

The runner saves a fallback note at once (the content stays searchable) and flags the item
(inbox_items.model_state, see 011_model_state.sql). `heal` is called on a timer by `pith run`: when
flagged items exist and the model probes healthy it requeues a few of them, oldest first, through
the normal non-destructive reprocess (edits are kept). A successful run clears the flag in _save; an
item the healthy model still cannot do is retried up to MAX_TRIES times, then it stays flagged for
the user to retry by hand."""
import logging

from pith.jobs import log_event

log = logging.getLogger(__name__)
MAX_TRIES = 3  # model runs on an item whose model was up but gave nothing usable
BATCH = 3      # items requeued per call, so a model that just came back is not swamped


def flagged(conn) -> int:
    """How many items were saved without the model (any state, any number of tries)."""
    return conn.execute("SELECT COUNT(*) FROM inbox_items WHERE model_state IS NOT NULL").fetchone()[0]


def heal(s, batch: int = BATCH) -> int:
    """Requeue up to `batch` flagged items if the model can answer now. -> how many were requeued.

    Never raises (it runs in a thread whose crash would stop `pith run`). Only processed items are
    taken, so one that is already queued or running is not queued twice. The model is probed only
    when there is something to heal."""
    try:
        rows = s.conn.execute(
            "SELECT id FROM inbox_items WHERE model_state IS NOT NULL AND status='processed'"
            " AND (model_state='pending' OR model_tries < ?) ORDER BY submitted_at LIMIT ?",
            (MAX_TRIES, batch)).fetchall()
        if not rows:
            return 0
        health = s.registry.model_health(fresh=True)  # not the cached answer: a model that just came
        # back must not wait out the ttl (this probes at most once per tick, and only with work queued)
        if health is None:  # no model is configured any more: there is nothing to wait for
            s.conn.execute("UPDATE inbox_items SET model_state=NULL, model_note=NULL, model_tries=0"
                           " WHERE model_state IS NOT NULL")
            return 0
        if not health.ok:
            return 0
        for r in rows:
            s.inbox.retry(r["id"])
            log_event(s.conn, r["id"], None, "heal", "info", "the model is back; running it on this item")
        log.info("model is back: requeued %d item(s) that were saved without it", len(rows))
        return len(rows)
    except Exception:  # pylint: disable=broad-exception-caught  # noqa: BLE001 - see docstring
        log.warning("heal failed", exc_info=True)
        return 0

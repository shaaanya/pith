"""Removing a save that failed or needs the user (Needs you → Remove)."""
import pytest

from pith.dashboard import api
from test_dashboard_api import NOTE, process


def _stuck(svc):
    r = api.inbox_submit(svc, {"text": "   "})  # empty -> needs_clarification
    process(svc, r["id"])
    assert api.inbox_get(svc, r["id"])["status"] == "needs_clarification"
    return r["id"]


def test_remove_forgets_a_stuck_save_and_its_history(svc):
    iid = _stuck(svc)
    assert api.inbox_remove(svc, iid) == {"ok": True}
    with pytest.raises(KeyError):
        api.inbox_get(svc, iid)
    for table in ("jobs", "processing_events", "external_ids", "deliveries"):
        assert not svc.conn.execute(f"SELECT 1 FROM {table} WHERE inbox_id=?", (iid,)).fetchone()
    assert all(r["id"] != iid for r in api.inbox_list(svc, None))


def test_remove_refuses_saves_that_are_not_dead_ends(svc):
    pending = api.inbox_submit(svc, {"text": NOTE})["id"]
    with pytest.raises(ValueError):
        api.inbox_remove(svc, pending)
    process(svc, pending)
    with pytest.raises(ValueError):  # processed: delete the note instead
        api.inbox_remove(svc, pending)
    with pytest.raises(KeyError):
        api.inbox_remove(svc, "nope")


def test_remove_refuses_a_failed_save_that_still_has_a_note(svc):
    iid = api.inbox_submit(svc, {"text": NOTE})["id"]
    process(svc, iid)
    svc.inbox.set_status(iid, "failed", "boom")
    with pytest.raises(ValueError, match="note"):
        api.inbox_remove(svc, iid)


def test_remove_refuses_while_a_job_is_queued(svc):
    iid = _stuck(svc)
    svc.inbox.retry(iid)
    svc.inbox.set_status(iid, "failed", "boom")  # status says dead, but a job is still queued
    with pytest.raises(ValueError, match="worked on"):
        api.inbox_remove(svc, iid)

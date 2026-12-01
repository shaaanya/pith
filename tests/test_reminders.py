"""Remind me on a date: set/clear/reset rules, due(), the API round trip, and Home ranking."""
import datetime as dt

import pytest

from pith import resurface
from pith.dashboard import api
from pith.domain.models import Candidate
from pith.store import entries, knowledge, reminders, state

NOW = dt.datetime(2026, 12, 9, 9, 0, tzinfo=dt.UTC)


def _note(conn, title="N", days=1, units=()):
    sid = knowledge.save_source(conn, url=f"http://x.test/{title}", title=title, author=None,
                                platform=None, content_type="web", blob_sha256=None,
                                text_sha256=title, extractor="web")
    (iid,) = knowledge.save_items(conn, sid, [Candidate(kind="note", title=title, body="b",
                                  data={"units": list(units)})], "m", [])
    when = reminders.stamp(NOW - dt.timedelta(days=days))
    conn.execute("UPDATE knowledge_items SET created_at=? WHERE id=?", (when, iid))
    return sid, iid


def _stamp_sent(conn, owner):
    conn.execute("UPDATE note_state SET reminded_at='2026-12-09T09:00:00Z' WHERE owner=?", (owner,))


def test_when_normalises_to_utc_and_rejects_junk():
    assert reminders.when("2026-12-09") == "2026-12-09T00:00:00Z"
    assert reminders.when("2026-12-09T10:00:00+01:00") == "2026-12-09T09:00:00Z"
    assert reminders.when("2026-12-09T09:00:00Z") == "2026-12-09T09:00:00Z"
    for bad in ("tomorrow", "", 5, None):
        with pytest.raises(ValueError):
            reminders.when(bad)


def test_note_reminder_set_clear_and_reset(svc):
    sid, _ = _note(svc.conn)
    got = state.set_state(svc.conn, sid, remind_at="2026-12-09T08:00:00Z")
    assert got["remind_at"] == "2026-12-09T08:00:00Z" and got["reminded_at"] is None
    _stamp_sent(svc.conn, sid)
    state.set_state(svc.conn, sid, remind_at="2026-12-09T08:00:00Z")  # same date: still sent
    assert state.get(svc.conn, sid)["reminded_at"]
    state.set_state(svc.conn, sid, remind_at="2026-12-10")  # re-dated: may come back again
    assert state.get(svc.conn, sid)["reminded_at"] is None
    _stamp_sent(svc.conn, sid)
    state.set_state(svc.conn, sid, done=True)
    assert state.get(svc.conn, sid)["reminded_at"]
    state.set_state(svc.conn, sid, done=False)  # un-done: may come back again
    assert state.get(svc.conn, sid)["reminded_at"] is None
    state.set_state(svc.conn, sid, remind_at=None)
    assert state.get(svc.conn, sid)["remind_at"] is None
    with pytest.raises(ValueError):
        state.set_state(svc.conn, sid, remind_at="soon")


def test_entry_reminder_set_clear_reset_and_survives_reprocess(svc):
    sid, iid = _note(svc.conn)
    (e,) = entries.sync(svc.conn, sid, iid, ["Book the ferry"])
    got = entries.set_remind(svc.conn, e["id"], "2026-12-09")
    assert got["remind_at"] == "2026-12-09T00:00:00Z"
    svc.conn.execute("UPDATE entries SET reminded_at='x' WHERE id=?", (e["id"],))
    entries.set_done(svc.conn, e["id"], True)
    entries.set_done(svc.conn, e["id"], False)
    assert svc.conn.execute("SELECT reminded_at FROM entries WHERE id=?",
                            (e["id"],)).fetchone()[0] is None
    (new,) = knowledge.save_items(svc.conn, sid, [Candidate(kind="note", title="v2", body="b")],
                                  "m", [])
    kept = entries.sync(svc.conn, sid, new, ["Something else"])
    assert [k["remind_at"] for k in kept if k["id"] == e["id"]] == ["2026-12-09T00:00:00Z"]
    assert entries.set_remind(svc.conn, e["id"], None)["remind_at"] is None
    with pytest.raises(KeyError):
        entries.set_remind(svc.conn, "nope", None)


def test_due_lists_dated_rows_that_are_not_done_or_hidden(svc):
    a, ia = _note(svc.conn, "a")
    b, _ = _note(svc.conn, "b")
    c, _ = _note(svc.conn, "c")
    d, _ = _note(svc.conn, "d")
    state.set_state(svc.conn, a, remind_at="2026-12-09T08:00:00Z")
    state.set_state(svc.conn, b, remind_at="2026-12-10")  # not yet
    state.set_state(svc.conn, c, remind_at="2026-12-01", done=True)
    state.set_state(svc.conn, d, remind_at="2026-12-01", hidden=True)
    (e,) = entries.sync(svc.conn, a, ia, ["Call Sam"])
    entries.set_remind(svc.conn, e["id"], "2026-12-08")
    got = reminders.due(svc.conn, NOW)
    assert [(r["kind"], r["item_id"]) for r in got] == [("entry", ia), ("note", ia)]
    assert got[0]["text"] == "Call Sam" and got[1]["title"] == "a"
    assert [r["kind"] for r in reminders.due(svc.conn, NOW - dt.timedelta(days=2))] == []
    entries.set_done(svc.conn, e["id"], True)
    assert [r["kind"] for r in reminders.due(svc.conn, NOW)] == ["note"]
    entries.set_done(svc.conn, e["id"], False)
    state.set_state(svc.conn, a, done=True)  # done with the note: its entries rest too
    assert reminders.due(svc.conn, NOW) == []


def test_api_round_trip_for_notes_and_entries(svc):
    _, iid = _note(svc.conn)
    out = api.item_update(svc, iid, {"remind_at": "2026-12-09"})
    assert out["state"]["remind_at"] == "2026-12-09T00:00:00Z"
    assert api.item_detail(svc, iid)["state"]["remind_at"] == "2026-12-09T00:00:00Z"
    assert api.library(svc, {})["items"][0]["state"]["remind_at"] == "2026-12-09T00:00:00Z"
    assert api.item_update(svc, iid, {"remind_at": None})["state"]["remind_at"] is None
    with pytest.raises(ValueError):
        api.item_update(svc, iid, {"remind_at": "next week"})
    sid = state.owner_of(svc.conn, iid)
    (e,) = entries.sync(svc.conn, sid, iid, ["Book the ferry"])
    got = api.entry_update(svc, e["id"], {"remind_at": "2026-12-09", "done": False})
    assert got["remind_at"] == "2026-12-09T00:00:00Z" and got["done_at"] is None
    assert api.entries(svc, {})["entries"][0]["remind_at"] == "2026-12-09T00:00:00Z"
    for bad in ({}, {"remind_at": 3}, {"done": "x"}, {"other": 1}):
        with pytest.raises(ValueError):
            api.entry_update(svc, e["id"], bad)


def test_resurfacing_ranks_a_due_note_first_and_keeps_it_until_done(svc):
    old, _ = _note(svc.conn, "Old try", 30)
    shelf_note = knowledge.get_item(svc.conn, svc.conn.execute(
        "SELECT id FROM knowledge_items WHERE source_id=?", (old,)).fetchone()[0])
    svc.conn.execute("UPDATE knowledge_items SET shelf_id='try', placement_by='rule' WHERE id=?",
                     (shelf_note["id"],))
    fresh, fid = _note(svc.conn, "Fresh", 1)  # too new to resurface on its own
    assert [g["id"] for g in resurface.resurface(svc.conn, NOW)] == [shelf_note["id"]]
    state.set_state(svc.conn, fresh, remind_at="2026-12-09T08:00:00Z")
    got = resurface.resurface(svc.conn, NOW)
    assert [g["id"] for g in got] == [fid, shelf_note["id"]]
    assert got[0]["kind"] == "remind" and got[0]["why"] == "You asked to see this today."
    _stamp_sent(svc.conn, fresh)  # already sent elsewhere: still on Home
    assert resurface.resurface(svc.conn, NOW + dt.timedelta(days=5))[0]["id"] == fid
    state.set_state(svc.conn, fresh, done=True)
    assert [g["id"] for g in resurface.resurface(svc.conn, NOW)] == [shelf_note["id"]]


def test_an_entry_reminder_brings_its_note_back_and_due_rows_pass_the_limit(svc):
    ids = []
    for i in range(4):
        sid, iid = _note(svc.conn, f"n{i}")
        state.set_state(svc.conn, sid, remind_at=f"2026-12-0{i + 1}")
        ids.append(iid)
    sid, iid = _note(svc.conn, "listy")
    (e,) = entries.sync(svc.conn, sid, iid, ["Book the ferry"])
    entries.set_remind(svc.conn, e["id"], "2026-12-09")
    got = resurface.resurface(svc.conn, NOW, limit=3)
    assert [g["id"] for g in got] == [*ids, iid]
    assert got[-1]["why"] == "You asked to see this today: “Book the ferry”."

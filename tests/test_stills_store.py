"""Stills in the library: saved with the source, served as images, removable, gone with the note."""
import pytest

from pith.dashboard import api
from pith.pipeline.extractors.base import Still
from pith.store import stills
from pith.store.db import transaction
from test_dashboard_api import NOTE, process

JPEG = b"\xff\xd8\xff\xe0" + b"pith"


def still(t, tag, caption="", kind="step"):
    return Still(t, JPEG + tag.encode(), caption, "speech" if caption else "", kind)


def a_note(svc):
    r = api.inbox_submit(svc, {"text": NOTE})
    process(svc)
    iid = api.inbox_get(svc, r["id"])["items"][0]["id"]
    return iid, api.item_detail(svc, iid)["source"]["id"]


def test_stills_come_back_in_order_with_the_item_and_are_served_as_images(svc):
    iid, sid = a_note(svc)
    stills.replace(svc.conn, svc.blobs, sid, [still(2.0, "a", "first"), still(5.5, "b", "second")])
    got = api.item_detail(svc, iid)["stills"]
    assert [(g["t"], g["caption"], g["origin"], g["kind"]) for g in got] == [
        (2.0, "first", "speech", "step"), (5.5, "second", "speech", "step")]
    path, ctype, inline = api.blob(svc, got[0]["blob_sha256"])
    assert ctype == "image/jpeg" and inline and path.read_bytes().endswith(b"a")


def test_a_blob_that_is_not_a_kept_picture_is_not_served(svc):
    with pytest.raises(KeyError):
        api.blob(svc, "0" * 64)


def test_a_removed_still_is_deleted_and_does_not_return_after_a_reprocess(svc):
    iid, sid = a_note(svc)
    stills.replace(svc.conn, svc.blobs, sid, [still(2.0, "a"), still(5.5, "b")])
    first, second = api.item_detail(svc, iid)["stills"]
    api.still_remove(svc, iid, str(first["id"]))
    assert not svc.blobs.exists(first["blob_sha256"]) and svc.blobs.exists(second["blob_sha256"])
    with pytest.raises(KeyError):
        api.blob(svc, first["blob_sha256"])
    stills.replace(svc.conn, svc.blobs, sid, [still(2.3, "c"), still(9.0, "d")])  # same picture comes back at 2.3 s
    assert [g["t"] for g in api.item_detail(svc, iid)["stills"]] == [9.0]
    with pytest.raises(KeyError):
        api.still_remove(svc, iid, str(first["id"]))  # already gone


def test_a_still_of_another_source_cannot_be_removed_through_this_note(svc):
    iid, sid = a_note(svc)
    svc.conn.execute("INSERT INTO sources(id, content_type) VALUES ('other', 'video')")
    stills.replace(svc.conn, svc.blobs, "other", [still(1.0, "z")])
    foreign = svc.conn.execute("SELECT id FROM source_stills WHERE source_id='other'").fetchone()["id"]
    for bad in (str(foreign), "nope", "99999"):
        with pytest.raises(KeyError):
            api.still_remove(svc, iid, bad)
    assert stills.for_source(svc.conn, "other") and not stills.for_source(svc.conn, sid)


def test_a_reprocess_with_no_stills_keeps_the_old_ones(svc):
    iid, sid = a_note(svc)
    stills.replace(svc.conn, svc.blobs, sid, [still(2.0, "a")])
    stills.replace(svc.conn, svc.blobs, sid, [])
    assert len(api.item_detail(svc, iid)["stills"]) == 1


def test_deleting_the_note_deletes_every_still_and_its_picture(svc):
    iid, sid = a_note(svc)
    stills.replace(svc.conn, svc.blobs, sid, [still(2.0, "a"), still(5.5, "b")])
    shown = api.item_detail(svc, iid)["stills"]
    api.still_remove(svc, iid, str(shown[0]["id"]))
    api.item_delete(svc, iid)
    assert svc.conn.execute("SELECT count(*) FROM source_stills").fetchone()[0] == 0
    assert not any(svc.blobs.exists(g["blob_sha256"]) for g in shown)


def test_the_same_picture_shared_by_two_sources_stays_until_the_last_is_gone(svc):
    iid, sid = a_note(svc)
    svc.conn.execute("INSERT INTO sources(id, content_type) VALUES ('twin', 'video')")
    both = [still(1.0, "same")]
    stills.replace(svc.conn, svc.blobs, sid, both)
    stills.replace(svc.conn, svc.blobs, "twin", both)
    sha = api.item_detail(svc, iid)["stills"][0]["blob_sha256"]
    stills.purge(svc.conn, svc.blobs, sid)
    assert svc.blobs.exists(sha)
    stills.purge(svc.conn, svc.blobs, "twin")
    assert not svc.blobs.exists(sha)


def test_a_rolled_back_save_keeps_the_old_pictures(svc):
    iid, sid = a_note(svc)
    stills.replace(svc.conn, svc.blobs, sid, [still(2.0, "a")])
    old = api.item_detail(svc, iid)["stills"][0]["blob_sha256"]
    with pytest.raises(RuntimeError):
        with transaction(svc.conn):
            stills.replace(svc.conn, svc.blobs, sid, [still(8.0, "b")])
            raise RuntimeError("later step failed")
    assert svc.blobs.exists(old) and [g["t"] for g in api.item_detail(svc, iid)["stills"]] == [2.0]


def test_a_picture_another_inbox_item_stores_survives_the_note_delete(svc):
    iid, sid = a_note(svc)
    sha = svc.blobs.put_bytes(JPEG + b"shared")
    stills.replace(svc.conn, svc.blobs, sid, [still(2.0, "shared")])
    svc.conn.execute("UPDATE inbox_items SET blob_sha256=? WHERE source_id=?", (sha, sid))
    api.item_delete(svc, iid)
    assert svc.blobs.exists(sha)

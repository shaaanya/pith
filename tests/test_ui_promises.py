"""What the dashboard tells the person must be true of the backend (see the UI promise audit)."""
from test_dashboard_api import NOTE, process

from pith.dashboard import api
from pith.pipeline import runner
from pith.pipeline.extractors.base import NeedsClarificationError


def _note_id(svc, inbox_id):
    items = api.inbox_get(svc, inbox_id)["items"]
    return next(i["id"] for i in items if i["kind"] in ("note", "summary"))


def test_deleted_note_leaves_search_and_library(svc):
    """"It disappears from the library and search": its insights go with it."""
    r = api.inbox_submit(svc, {"text": NOTE})
    process(svc)
    assert api.search(svc, "Quokkas", {})["hits"]
    api.item_delete(svc, _note_id(svc, r["id"]))
    assert api.library(svc, {})["total"] == 0
    assert not api.search(svc, "Quokkas", {})["hits"]


def test_saving_again_after_delete_reads_it_again(svc):
    """A text or a file that was deleted is read again, not reported as "already saved"."""
    for body in ({"text": NOTE}, {"file": NOTE.encode(), "filename": "q.txt"}):
        r = api.inbox_submit(svc, body)
        process(svc)
        api.item_delete(svc, _note_id(svc, r["id"]))
        again = api.inbox_submit(svc, body)
        process(svc)
        assert not again["duplicate"] and api.library(svc, {})["total"] == 1
        api.item_delete(svc, api.library(svc, {})["items"][0]["id"])


def test_reprocessing_an_edited_note_keeps_one_note(svc):
    """"Your edits are kept if Pith reads this note again": the edit is the note, not a second."""
    r = api.inbox_submit(svc, {"text": NOTE})
    process(svc)
    nid = _note_id(svc, r["id"])
    api.item_update(svc, nid, {"title": "Mine", "body": "my words"})
    api.item_reprocess(svc, nid)
    process(svc)
    items = api.library(svc, {})["items"]
    assert [i["title"] for i in items] == ["Mine"]


def test_search_in_options_work(svc):
    """"Notes only" finds notes made without a model; "Source passages only" finds passages."""
    api.inbox_submit(svc, {"text": NOTE})
    process(svc)
    assert {h["kind"] for h in api.search(svc, "Quokkas", {"kind": "note"})["hits"]} == {"summary"}
    hits = api.search(svc, "Quokkas", {"kind": "segment"})["hits"]
    assert {h["kind"] for h in hits} == {"segment"}


def test_unpasteable_problem_says_so_on_first_failure(svc, monkeypatch):
    """No paste box for a problem pasted text cannot fix: the stored reason says so up front."""
    def boom(*_a, **_k):
        raise NeedsClarificationError("media has no audio track to transcribe")
    monkeypatch.setitem(runner.EXTRACTORS, "note", boom)
    r = api.inbox_submit(svc, {"text": NOTE})
    process(svc)
    assert "cannot fix this" in api.inbox_get(svc, r["id"])["error"]

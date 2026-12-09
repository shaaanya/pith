"""F3 evidence records on note-v1 units: origin, relation, staleness, edits. No model beyond a stub."""
import json

import pytest

from pith.dashboard import api
from pith.domain.models import SegmentIn
from pith.pipeline import evidence, runner

from test_note_e2e import TEXT, with_model

SRC = ("Dana noted that pgbouncer pools connections and cut idle sessions from 400 to 60 in the "
       "staging test. Marcus asked about failover. The team will not roll it out before March.")


def rec(claim, segs, kind="", via="", prefer=0):
    return evidence.records_for(claim, segs, kind, via, prefer)


def test_verbatim_unit_is_a_quotation_whose_span_slices_the_raw_segment():
    seg = SegmentIn(0, SRC, "char=0-200")
    (r,) = rec("Pgbouncer  pools connections and cut idle sessions from 400 to 60.", [seg])
    assert r["relation"] == "quotation"
    a, b = r["span"]
    assert SRC[a:b].casefold().split() == "pgbouncer pools connections and cut idle sessions from 400 to 60".split()


def test_paraphrase_is_mechanical_not_a_quotation_and_fabrication_is_unverified():
    seg = SegmentIn(0, SRC, "char=0-200")
    (p,) = rec("Idle sessions dropped from 400 to 60 after pgbouncer pooled connections", [seg])
    assert p["relation"] == "mechanical" and SRC[slice(*p["span"])].startswith("Dana noted")
    (f,) = rec("The cluster survives losing three regions at once", [seg])
    assert f["relation"] == "unverified" and f["span"] is None
    (n,) = rec("The team will roll it out before March", [seg])  # negation flipped
    assert n["relation"] == "unverified"
    (d,) = rec("Idle sessions dropped from 400 to 90 after pgbouncer pooled connections", [seg])
    assert d["relation"] == "unverified"  # a number the sentence lacks


def test_origin_from_locator_kind_and_visual_marker():
    assert evidence.origin_of("description", "video") == "author_caption"
    assert evidence.origin_of("t=0-9", "video") == "asr"
    assert evidence.origin_of("char=0-9", "image", "vision") == "vision_description"
    assert evidence.origin_of("char=0-9", "image", "ocr") == "ocr"
    assert evidence.origin_of("vision", "image", "ocr") == "vision_description"
    assert evidence.origin_of("char=0-9", "web") == "source_text"
    segs = [SegmentIn(0, "He said the demo uses Redis for caching. [visual] A slide titled Postgres tuning.", "t=0-9")]
    assert rec("The demo uses Redis for caching", segs, "video")[0]["origin"] == "asr"
    (v,) = rec("A slide titled Postgres tuning", segs, "video")
    assert v["origin"] == "vision_description"


@pytest.mark.parametrize("locator, kind, via, origin", [
    ("ocr", "", "", "ocr"),
    ("vision", "", "", "vision_description"),
    ("t=30;ocr", "video", "", "ocr"),
    ("t=30;vision", "video", "", "vision_description"),
    ("page=4;ocr", "pdf", "", "ocr"),
    ("page=4;vision", "pdf", "", "vision_description"),
    ("page=4;table=2", "pdf", "", "source_text"),
    ("page=4", "pdf", "", "source_text"),
    ("t=30", "video", "", "asr"),
    ("description", "video", "", "author_caption"),
    ("char=0-9", "image", "ocr", "ocr"),
    ("char=0-9", "image", "vision", "vision_description"),
    ("char=0-9", "video", "", "asr"),
    ("char=0-9", "audio", "", "asr"),
    ("char=0-9", "note", "", "user"),
    ("page=4;ocrx", "pdf", "", "source_text"),
    ("t=30;visionary", "video", "", "asr"),
])
def test_origin_of_reads_whole_locator_tokens(locator, kind, via, origin):
    assert evidence.origin_of(locator, kind, via) == origin


def test_speech_and_frame_keep_their_own_origin_for_one_claim():
    segs = [SegmentIn(0, "We migrate the billing service to Postgres tonight", "t=0-9"),
            SegmentIn(1, "A slide: migrate the billing service to Postgres", "vision")]
    out = rec("Migrate the billing service to Postgres", segs, "video")
    assert {r["origin"] for r in out} == {"asr", "vision_description"}


def test_vision_only_support_never_displays_as_a_source_quotation():
    segs = [SegmentIn(0, "The receipt total is 48 dollars", "char=0-30")]
    (r,) = rec("The receipt total is 48 dollars", segs, "image", "vision")
    assert r["relation"] == "quotation" and r["origin"] == "vision_description"
    view = evidence.render([r], "The receipt total is 48 dollars", {0: {"id": 1, "text": segs[0].text}})
    assert view["state"] == "check"
    assert all(e["relation"] != "quotation" for e in view["entries"])
    assert "AI description" in view["entries"][0]["origin_label"]
    ocr = rec("The receipt total is 48 dollars", segs, "image", "ocr")
    assert evidence.render(ocr, "The receipt total is 48 dollars", {0: {"id": 1, "text": segs[0].text}})["state"] == "source_backed"


def _saved(svc):
    with_model(svc)
    iid = svc.inbox.submit(adapter="cli", text=TEXT).id
    runner.process(svc, iid)
    note = svc.conn.execute("SELECT * FROM knowledge_items WHERE kind='note'").fetchone()
    unit = svc.conn.execute("SELECT * FROM knowledge_items WHERE kind='unit' ORDER BY rowid").fetchone()
    return note, unit


def test_pipeline_stores_records_on_note_units_and_unit_items(svc):
    note, unit = _saved(svc)
    units = json.loads(note["data_json"])["units"]
    assert units and all(u["records"] and u["records"][0]["checker"] == "mechanical" for u in units)
    assert json.loads(unit["data_json"])["records"][0]["relation"] in ("quotation", "mechanical")
    detail = api.item_detail(svc, note["id"])
    assert all(u["evidence"]["state"] == "source_backed" for u in detail["note"]["units"])
    assert detail["note"]["units"][0]["evidence"]["entries"][0]["quote"]


def test_edited_claim_drops_the_old_relation_and_keeps_it_in_history(svc):
    _, unit = _saved(svc)
    before = api.item_detail(svc, unit["id"])["support"]
    assert before["state"] == "source_backed"
    api.item_update(svc, unit["id"], {"body": "Roll pgbouncer out to production next week"})
    after = api.item_detail(svc, unit["id"])["support"]
    assert after["state"] == "yours"
    assert all(e["relation"] == "unverified" and e["stale"] and e["quote"] is None for e in after["entries"])
    old = svc.conn.execute("SELECT data_json FROM knowledge_versions WHERE item_id=?", (unit["id"],)).fetchone()
    assert json.loads(old["data_json"])["records"][0]["relation"] in ("quotation", "mechanical")


def test_changed_segment_text_marks_records_stale(svc):
    note, _ = _saved(svc)
    svc.conn.execute("UPDATE segments SET text = text || ' (revised)' WHERE source_id=?", (note["source_id"],))
    detail = api.item_detail(svc, note["id"])
    assert all(u["evidence"]["state"] == "check" and u["evidence"]["entries"][0]["stale"]
               for u in detail["note"]["units"])


def test_deep_link_ignores_the_origin_token():
    from pith.retrieval.ask import deep_link
    assert deep_link("youtube", "https://youtu.be/x", "t=30;ocr") == deep_link("youtube", "https://youtu.be/x", "t=30")
    assert deep_link("youtube", "https://youtu.be/x", "t=30;ocr").endswith("t=30s")
    assert deep_link("web", "https://e.com/a.pdf", "page=4;vision") == "https://e.com/a.pdf#page=4"
    assert deep_link("web", "https://e.com/a.pdf", "page=4;table=2") == "https://e.com/a.pdf#page=4"

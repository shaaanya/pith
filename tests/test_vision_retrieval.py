"""A machine reading of a picture, page or frame is an unverified interpretation: it is stored beside
the source but stays out of default search and Ask."""
import json
from types import SimpleNamespace

import pytest

from pith.domain.models import SegmentIn
from pith.pipeline import evidence, runner
from pith.pipeline.extractors import image
from pith.pipeline.extractors.base import ExtractCtx
from pith import access
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult
from pith.providers.registry import Registry
from pith.retrieval import index
from pith.retrieval.ask import retrieve
from pith.retrieval.search import search, search_ex
from pith.store import knowledge

SPEECH = "the quarterly walrus budget was approved by the board"
READING = "a zeppelin hovering over a harbour at dusk"


def store(svc, segs, content_type="video"):
    """Save one source with the given (text, locator) segments and index it; return its id."""
    sid = knowledge.save_source(svc.conn, url="https://example.com/v", title="clip", author=None,
                                platform="web", content_type=content_type, blob_sha256=None,
                                text_sha256="x", extractor="test")
    knowledge.save_segments(svc.conn, sid, [SegmentIn(i, t, loc) for i, (t, loc) in enumerate(segs)])
    return sid


def texts(hits):
    return " | ".join(h.text or h.snippet for h in hits)


@pytest.fixture(name="clip")
def clip_fixture(svc, use_embedder):
    use_embedder(svc)
    sid = store(svc, [(SPEECH, "t=0-9"), (READING, "t=0;vision")])
    index.embed_pending(svc)
    return sid


@pytest.mark.parametrize("mode", ["fts", "hybrid"])
def test_reading_is_absent_from_default_search_and_present_with_opt_in(svc, clip, mode):
    kw = {"filters": {"kind": "segment"}} if mode == "fts" else {}
    assert "zeppelin" not in texts(search(svc, "zeppelin harbour", mode=mode, **kw))
    got = search_ex(svc, "zeppelin harbour", mode=mode, interpretations=True, **kw).hits
    assert any(h.locator == "t=0;vision" and h.source_id == clip for h in got)


def test_speech_of_the_same_item_stays_searchable_with_its_locator(svc, clip):
    got = search(svc, "walrus budget")
    assert [h.locator for h in got] == ["t=0-9"] and got[0].source_id == clip


def test_ask_excerpts_never_carry_the_reading(svc, clip):  # the answer prompt is built from these
    a = retrieve(svc, "what hovered over the harbour zeppelin")
    assert "zeppelin" not in " ".join(e.text for e in a.retrieved)
    b = retrieve(svc, "walrus budget board")
    assert b.retrieved and all("zeppelin" not in e.text for e in b.retrieved)


def test_a_source_with_only_a_reading_has_no_hit_but_its_segment_is_stored(svc, use_embedder):
    use_embedder(svc)
    sid = store(svc, [(READING, "vision")], "image")
    index.embed_pending(svc)
    assert not search(svc, "zeppelin harbour")
    assert not search(svc, "zeppelin harbour", filters={"kind": "segment"})
    row = svc.conn.execute("SELECT text FROM segments WHERE source_id=?", (sid,)).fetchone()
    assert row["text"] == READING


def test_reading_goes_when_the_source_is_reprocessed_without_it(svc, clip):
    knowledge.save_segments(svc.conn, clip, [SegmentIn(0, SPEECH, "t=0-9")])
    assert not svc.conn.execute("SELECT 1 FROM segments WHERE locator LIKE '%vision%'").fetchone()
    assert not search_ex(svc, "zeppelin", interpretations=True).hits


def test_a_library_without_describe_is_unchanged(svc):
    store(svc, [(SPEECH, "t=0-9"), ("more speech here", "t=9-18")])
    assert [h.locator for h in search(svc, "walrus budget", filters={"kind": "segment"})] == ["t=0-9"]


def test_vision_only_image_gets_a_vision_locator(tmp_path):
    img = tmp_path / "p.jpg"
    img.write_bytes(b"x")
    row = {"blob_sha256": "abc", "original_filename": "photo.jpg", "canonical_url": None}
    vis = SimpleNamespace(describe=lambda ps, pr, **_: READING)
    reg = SimpleNamespace(first=lambda cap: vis if cap == "describe" else None)
    out = image.extract(ExtractCtx(row, SimpleNamespace(path=lambda s: img), reg, None))
    assert out.sections == [("vision", READING)]
    assert runner._pieces(out) == [(READING, "vision")]  # pylint: disable=protected-access
    assert evidence.origin_of("vision", "image", "vision") == "vision_description"


READING_LONG = ("A zeppelin hovers above a quiet harbour at dusk. Fishing boats rest along the stone quay. "
                "A lighthouse on the far headland sends a slow beam over the water.")


class Describer:  # pylint: disable=too-few-public-methods  # scripted vision backend
    locality, name = "local", "v"

    def describe(self, paths, prompt, **_):
        """The same reading for every picture."""
        return READING_LONG


class Reader:  # pylint: disable=too-few-public-methods  # scripted OCR backend
    locality, name = "local", "o"

    def read(self, path):
        """Printed words on the picture."""
        return "Harbour tide table printed beside the quay gate, walrus ferry leaves at nine."


def submit_image(svc, monkeypatch, **backends):
    orig = svc.registry.first
    monkeypatch.setattr(svc.registry, "first", lambda cap: backends.get(cap) or orig(cap))
    iid = svc.inbox.submit(adapter="t", file=b"\x89PNG fake", filename="p.png").id
    runner.process(svc, iid)
    return svc.inbox.get(iid)["source_id"]


def no_reading_hit(svc, word):
    kinds = ("fts", "hybrid")
    for mode in kinds:
        assert word not in " ".join(f"{h.title} {h.snippet} {h.text}" for h in search(svc, word, mode=mode)).lower(), mode
    assert word not in " ".join(e.text.lower() for e in retrieve(svc, f"what about the {word}").retrieved)


def test_items_made_only_from_a_vision_reading_are_listed_but_not_retrieved(svc, use_embedder, monkeypatch):
    use_embedder(svc)
    sid = submit_image(svc, monkeypatch, describe=Describer())
    index.embed_pending(svc)
    items = svc.conn.execute("SELECT id, title, body FROM knowledge_items WHERE source_id=? AND deleted_at IS NULL",
                             (sid,)).fetchall()
    assert items and any("zeppelin" in (i["body"] or "").lower() for i in items)
    for word in ("zeppelin", "lighthouse", "quay"):
        no_reading_hit(svc, word)
    assert search_ex(svc, "zeppelin", interpretations=True).hits
    assert {m["id"] for m in access.members(svc)} >= {i["id"] for i in items if i["id"]}
    assert access.read_source(svc, sid)["segments"][0]["text"] == READING_LONG


def test_deleting_the_items_leaves_nothing_to_find(svc, use_embedder, monkeypatch):
    use_embedder(svc)
    sid = submit_image(svc, monkeypatch, describe=Describer())
    for (iid,) in svc.conn.execute("SELECT id FROM knowledge_items WHERE source_id=?", (sid,)).fetchall():
        knowledge.delete_item(svc.conn, iid)
    assert not search_ex(svc, "zeppelin", interpretations=True).hits


def test_a_model_note_over_a_vision_only_source_is_not_retrieved_either(svc, use_embedder, monkeypatch):
    use_embedder(svc)
    heuristic = HeuristicBackend()
    heuristic.type = "heuristic"
    svc.registry = Registry({"f": Model(), "heuristic": heuristic}, {}, {"distill": ["f"]}, False)
    submit_image(svc, monkeypatch, describe=Describer())
    index.embed_pending(svc)
    for word in ("zeppelin", "lighthouse"):
        no_reading_hit(svc, word)


class Model:  # pylint: disable=too-few-public-methods  # scripted note model restating the reading
    locality, type, name = "local", "fake", "f"
    capabilities = Capabilities(text=True, context_window=8192)

    def generate(self, messages, *, json_schema=None, max_tokens=None):  # pylint: disable=unused-argument
        """Units that restate the sentences of the reading."""
        units = [{"type": "fact", "text": t.strip(".")} for t in READING_LONG.split(". ")]
        return GenResult(json.dumps({"context": "A harbour at dusk.", "gaps": [], "entities": [],
                                     "units": units}), "m", "f")


def test_ocr_text_of_the_same_image_stays_retrievable(svc, use_embedder, monkeypatch):
    use_embedder(svc)
    submit_image(svc, monkeypatch, ocr=Reader(), describe=Describer())
    index.embed_pending(svc)
    assert search(svc, "walrus ferry nine")
    no_reading_hit(svc, "zeppelin")
